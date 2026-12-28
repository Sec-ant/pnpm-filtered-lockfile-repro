# Full and filtered installs disagree on a peer snapshot

With `dedupePeers: true`, filtering to one workspace project removes an unreachable snapshot from `pnpm-lock.yaml`. The next full install adds it back. No manifest or dependency version changes.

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
