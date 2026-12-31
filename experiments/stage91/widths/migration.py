"""Migrate the 1.0.1 LimitStage caller, executable and library, then roll back."""

import argparse
import json
import sys
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools import project as live
from ...legacy_patch import release_tree
from ...stage76 import inventory
from .__main__ import ROOT


def check(work, kit, current, legacy):
    project, cache = work / "project", work / "cache"
    manifest, lock = project / "xdl.toml", project / "xdl.lock"
    project.mkdir()
    for name in ("LimitStage.xdl", "short.jsonl"):
        copyfile(kit / "examples/std" / name, project / name)
    manifest.write_text('version=1\ntop="LimitStage"\nsource="LimitStage.xdl"\n'
                        'library_roots=["stdlib"]\n[tests]\nsuite="short.jsonl"\n')

    def run(api, compiler, create):
        build = api.build
        request = build(manifest, compiler, cache=cache, write_lock=create, locked=not create)
        hot = build(manifest, compiler, cache=cache, locked=True)
        cold = build(manifest, compiler, locked=True)
        require(request.artifacts == hot.artifacts == cold.artifacts, "artifact mismatch")
        unit = hot.report["units"]["@root"]
        require(unit["state"] == "reused" and "notices" not in unit, "cold or noisy")
        require(cold.report["units"]["@root"] == dict(unit, state="rebuilt"), "cache drift")
        return unit, hot.artifacts["signature"]

    def stale(api, compiler):
        before = inventory(project), inventory(cache)
        for strict in (False, True):
            for directory in (None, cache):
                try:
                    api.build(manifest, compiler, cache=directory, locked=strict)
                except api.ProjectError as exc:
                    require(exc.code == "E_LOCK", str(exc))
                else:
                    raise ValueError("stale lock accepted")
                require(before == (inventory(project), inventory(cache)), "rejection changed state")

    pin = json.loads((ROOT / "experiments/patch_release/build.json").read_text())
    require(live.digest(kit / "xdl") == pin["package"]["compiler"], "wrong baseline")
    copytree(kit / "stdlib", project / "stdlib")
    previous, signature = run(legacy, kit / "xdl", True)
    saved = lock.read_bytes()
    (project / "stdlib").rename(work / "old")
    copytree(ROOT / "stdlib", project / "stdlib")
    # Move the source, root manifest and lock together, preserving the actual
    # stale lock bytes for all four failure checks in each direction.
    original_manifest = manifest.read_text()
    manifest = manifest.rename(project / "xumi.toml")
    manifest.write_text(original_manifest.replace("LimitStage.xdl", "LimitStage.xum"))
    lock = lock.rename(project / "xumi.lock")
    source = (project / "LimitStage.xdl").rename(project / "LimitStage.xum")
    previous_text = source.read_text()
    source.write_text(previous_text.replace("Q.XNarrow", "Q.narrow")
                      .replace("Q.XExtend", "Q.extend").replace("flow.XStored", "flow.stored"))
    stale(live, current)
    updated, now = run(live, current, True)
    require(lock.read_bytes() != saved and previous["key"] != updated["key"], "no update")
    require(signature["format"] == "xdl-signature-v1" and signature["source"] == "LimitStage.xdl",
            "wrong baseline signature")
    require(now == dict(signature, format="xumi-signature-v1", source="LimitStage.xum"), "signature")
    require(previous["traces"] == updated["traces"], "trace mismatch")
    trace = updated["traces"]["suite"]
    require(trace["engine"] == "interpreter" and trace["samples"] == trace["checked"] == 10,
            "missing checked samples")
    (project / "stdlib").rename(work / "updated")
    (work / "old").rename(project / "stdlib")
    source.rename(project / "LimitStage.xdl").write_text(previous_text)
    manifest = manifest.rename(project / "xdl.toml")
    manifest.write_text(original_manifest)
    lock = lock.rename(project / "xdl.lock")
    stale(legacy, kit / "xdl")
    lock.write_bytes(saved)
    require(run(legacy, kit / "xdl", False) == (previous, signature), "rollback drift")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", type=Path, default=ROOT / "target/v101/revised/published-download/kit")
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp, release_tree(catalog=True) as tree:
        # The old binary predates native project mode; use its own project reader.
        sys.path.insert(0, str(tree))
        try:
            from xdl_tools import project as legacy
            require(Path(legacy.__file__).is_relative_to(tree), "wrong historical project reader")
            check(Path(tmp), args.kit.resolve(), args.compiler.resolve(), legacy)
        finally:
            sys.path.pop(0)
    print("LimitStage: cold/hot upgrade and rollback, 8 stale-lock rejections")
