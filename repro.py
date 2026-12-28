#!/usr/bin/env python3
"""Reproduce an orphan snapshot when alternating full and filtered pnpm installs."""

import argparse
import difflib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile


def pack(root, name, version, peers):
    manifest = dict(name=name, version=version, peerDependencies=peers)
    data = json.dumps(manifest).encode()
    info = tarfile.TarInfo("package/package.json")
    info.size = len(data)
    with tarfile.open(root / f"{name}-{version}.tgz", "w:gz") as archive:
        archive.addfile(info, io.BytesIO(data))


def reproduce(root, pnpm, env, dedupe):
    project = root / dedupe
    project.mkdir()
    (project / "package.json").write_text('{"name":"root","private":true}')
    (project / "pnpm-workspace.yaml").write_text(
        f"packages: ['host-*']\ndedupePeers: {dedupe}\n"
        "overrides:\n  runtime: file:../runtime-1.0.0.tgz\n"
    )
    for host, version in [("host-a", "5.7.3"), ("host-b", "6.0.3")]:
        deps = {"compiler": f"file:../../compiler-{version}.tgz",
                "plugin": "file:../../plugin-1.0.0.tgz"}
        # Only host B needs pnpm to auto-install the plugin's runtime peer.
        if host == "host-a":
            deps["runtime"] = "file:../../runtime-1.0.0.tgz"
        (project / host).mkdir()
        (project / host / "package.json").write_text(json.dumps(
            dict(name=host, version="1.0.0", dependencies=deps)
        ))

    def install(*args):
        cmd = [pnpm, "install", "--offline", "--ignore-scripts", "--lockfile-only",
               "--no-prefer-frozen-lockfile", "--store-dir", str(project / "store"), *args]
        result = subprocess.run(cmd, cwd=project, env=env, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if result.returncode:
            print(result.stdout)
            result.check_returncode()
        return (project / "pnpm-lock.yaml").read_bytes().decode()

    def keys(lock):
        snapshots = lock.split("\nsnapshots:\n", 1)[1]
        return {k.strip("'\"") for k in re.findall(r"^  (\S+):", snapshots, re.M)}

    first, filtered, last = install(), install("--filter", "host-a"), install()
    counts = [len(keys(lock)) for lock in (first, filtered, last)]
    print(f"dedupePeers={dedupe} full -> filtered -> full: {counts} "
          f"restored={first == last} all_identical={first == filtered == last}")
    diff = difflib.unified_diff(first.splitlines(True), filtered.splitlines(True),
                                fromfile="full", tofile="filtered", n=0)
    print("".join(diff), end="")
    for key in sorted(keys(first) - keys(filtered)):
        if key.startswith("runtime@"):
            # This fixture uses the full file: reference on every runtime edge.
            ref = key.split("@", 1)[1]
            print(f"Occurrences of {ref} in the full lockfile (including its key): {first.count(ref)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pnpm", nargs="?", default="pnpm")
    args = parser.parse_args()
    binary = shutil.which(args.pnpm)
    if not binary:
        parser.error(f"Executable not found: {args.pnpm}")
    pnpm = os.path.abspath(binary)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        env = dict(PATH=os.environ["PATH"], HOME=tmp, TMPDIR=tmp,
                   XDG_CACHE_HOME=str(root / "cache"), XDG_DATA_HOME=str(root / "data"),
                   XDG_CONFIG_HOME=str(root / "config"))
        print("pnpm", subprocess.check_output([pnpm, "--version"], cwd=root, env=env, text=True).strip())
        pack(root, "compiler", "5.7.3", {})
        pack(root, "compiler", "6.0.3", {})
        pack(root, "runtime", "1.0.0", {"compiler": "*"})
        pack(root, "plugin", "1.0.0", {"runtime": "1.0.0"})
        for value in ("true", "false"):
            reproduce(root, pnpm, env, value)
