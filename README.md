# Full and filtered installs disagree on a peer snapshot

With `dedupePeers: true`, filtering to one workspace project removes an unreachable snapshot from `pnpm-lock.yaml`. The next full install adds it back. No manifest or dependency version changes.

See [how to keep the lockfile stable](#workaround-on-pnpm-12) and [where pnpm could prune the extra snapshot](#proposed-fix).

## Reproduce

Use pnpm 12.31.0. The [committed lockfile](pnpm-lock.yaml) comes from a full install. All dependencies are local directories, so you can run the comparison offline.

```sh
git clone https://github.com/Sec-ant/pnpm-filtered-lockfile-repro.git
cd pnpm-filtered-lockfile-repro
pnpm install --offline --lockfile-only --ignore-scripts --no-prefer-frozen-lockfile --filter host-a
git diff -- pnpm-lock.yaml
pnpm install --offline --lockfile-only --ignore-scripts --no-prefer-frozen-lockfile
git diff -- pnpm-lock.yaml
```

Keep `--no-prefer-frozen-lockfile` on both commands to force resolution. The first diff removes four lines. The second is empty.

```diff
-
-  runtime@file:packages/runtime(compiler@file:packages/compiler-6):
-    dependencies:
-      compiler: file:packages/compiler-6
```

## Why the snapshot is unreachable

[Host A](host-a/package.json) and [host B](host-b/package.json) both depend on a [plugin](packages/plugin/package.json) that needs `runtime` as a peer. [Runtime](packages/runtime/package.json) itself needs `compiler` as a peer.

| Host | Compiler | How it gets runtime |
| --- | --- | --- |
| `host-a` | 5.7.3 | Direct dependency |
| `host-b` | 6.0.3 | Auto-installed peer |

The [override](pnpm-workspace.yaml) points both hosts to the same runtime directory. With deduplication enabled they share one plugin snapshot. That snapshot references runtime with compiler 5. The reference to runtime with compiler 6 appears only in its own key.

## Expected behavior and control

Full and filtered resolution should agree on the shared lockfile when the reachable graph stays the same.

To compare, set `dedupePeers: false` in `pnpm-workspace.yaml`. Run the full command once and save that lockfile as the new baseline. Compare the next filtered and full installs to that file. The snapshot counts below are the same on pnpm 12.29.0, 12.30.0, 12.30.1 and 12.31.0.

| dedupePeers | Full | Filtered | Full again |
| --- | ---: | ---: | ---: |
| `true` | 5 | 4 | 5 |
| `false` | 6 | 6 | 6 |

The two full lockfiles are byte-for-byte identical in each case. With the setting off, the filtered lockfile is also identical.

## Workaround on pnpm 12

With `dedupePeers: true`, run one final full resolution before committing to restore the full-install baseline. This keeps the unreachable snapshot but avoids committing the back-and-forth diff.

```sh
pnpm install --offline --lockfile-only --ignore-scripts --no-prefer-frozen-lockfile
```

If you can change which plugin instances the hosts share, the following change also makes the lockfile stable in the example.

```diff
 packages: ['host-*']
-dedupePeers: true
+dedupePeers: false
 overrides:
   runtime: file:./packages/runtime
```

## Proposed fix

**Prune unreachable snapshots after the full install has finalized all importer entries.** Start at every project in the shared lockfile, including those outside the filter.

[Filtered installs](https://github.com/pnpm/pnpm/blob/b5cc5461612fcf75c9e6cb286a670fa4fb19f0d8/pnpm/crates/deps-restorer/src/current_lockfile.rs#L152-L175) merge the unselected projects and then walk dependencies from all importers. The [full build](https://github.com/pnpm/pnpm/blob/b5cc5461612fcf75c9e6cb286a670fa4fb19f0d8/pnpm/crates/package-manager/src/install_with_fresh_lockfile/lockfile_build.rs#L316-L362) can keep an extra provider after two plugin instances collapse to one.

The patch reuses [`prune_unreachable_packages`](https://github.com/pnpm/pnpm/blob/b5cc5461612fcf75c9e6cb286a670fa4fb19f0d8/pnpm/crates/package-manager/src/fast_update_lockfile.rs#L163-L221) on unfiltered builds with `dedupePeers` enabled. It keeps the existing cleanup for explicit peer removal and runs the walk only once when both conditions apply. This adds a graph walk to the affected full builds.

With the patch, a fresh full install, a filtered install for `host-a` and another full install all produced the same four snapshots. Filtering to `host-b` also left the file unchanged. With deduplication off, all six remained. I also made the compiler 6 variant reachable through a regular, development or optional dependency of host B. All three controls retained that variant and passed a frozen install.

<details>
<summary>View the candidate patch for pnpm</summary>

This is a candidate source change for [pnpm/pnpm at `b5cc546161`](https://github.com/pnpm/pnpm/commit/b5cc5461612fcf75c9e6cb286a670fa4fb19f0d8). To inspect it in that checkout, save the diff with a final newline as `03-filtered-lockfile.patch` and run `git apply --check 03-filtered-lockfile.patch`.

```diff
diff --git a/pnpm/crates/package-manager/src/install_with_fresh_lockfile/lockfile_build.rs b/pnpm/crates/package-manager/src/install_with_fresh_lockfile/lockfile_build.rs
index e2b89dcf02..13d3a3ad07 100644
--- a/pnpm/crates/package-manager/src/install_with_fresh_lockfile/lockfile_build.rs
+++ b/pnpm/crates/package-manager/src/install_with_fresh_lockfile/lockfile_build.rs
@@ -328,12 +328,14 @@ pub(super) fn build_lockfile(
         })?;
     let mut built = splice.apply(freshly_resolved)?;
     bumps.apply(&mut built, importer_manifests);
-    prune_uninstalled_explicit_peers(
-        &mut built,
-        importer_manifests,
-        selected_importer_ids,
-        prune_explicit_peers,
-    );
+    if prune_explicit_peers {
+        prune_uninstalled_explicit_peers(&mut built, importer_manifests, selected_importer_ids);
+    }
+    // A shared peer snapshot can leave a provider unreachable. Filtered installs
+    // already take the closure when they merge the other importers.
+    if prune_explicit_peers || (config.dedupe_peers && selected_importer_ids.is_none()) {
+        crate::fast_update_lockfile::prune_unreachable_packages(&mut built);
+    }
     crate::lockfile_patched_deps::filter_unused_config_dep_patches(config, &mut built);
     Ok(built)
 }
@@ -341,15 +343,10 @@ fn prune_uninstalled_explicit_peers(
     lockfile: &mut Lockfile,
     importer_manifests: &BTreeMap<String, &PackageManifest>,
     selected_importer_ids: Option<&std::collections::HashSet<String>>,
-    enabled: bool,
 ) {
-    if !enabled {
-        return;
-    }
     // Explicitly selected peers must reach resolution so update can settle
     // their manifest ranges. With automatic installation disabled they do not
-    // belong in the saved importer, so remove the temporary direct entries and
-    // any package snapshots that only those entries reached.
+    // belong in the saved importer.
     for (importer_id, manifest) in importer_manifests {
         if selected_importer_ids.is_some_and(|ids| !ids.contains(importer_id)) {
             continue;
@@ -358,7 +355,6 @@ fn prune_uninstalled_explicit_peers(
             pnpm_lockfile::prune_undeclared_importer_deps(importer, None, manifest, false);
         }
     }
-    crate::fast_update_lockfile::prune_unreachable_packages(lockfile);
 }
 impl<'a> FreshLockfileInputs<'a> {
     fn importer_entries(&self) -> BTreeMap<String, ImporterLockfileInput<'a>> {
```

</details>
