"""Migrate the 1.0.1 LimitStage caller, executable and library, then roll back."""

import argparse
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from xdl_tools.coverage import require
from xdl_tools.project import build, digest, ProjectError
from ...stage76 import inventory
from .__main__ import ROOT


def check(work, kit, current):
    project, cache = work / "project", work / "cache"
    manifest, lock = project / "xdl.toml", project / "xdl.lock"
    project.mkdir()
    for name in ("LimitStage.xdl", "short.jsonl"):
        copyfile(kit / "examples/std" / name, project / name)
    manifest.write_text('version=1\ntop="LimitStage"\nsource="LimitStage.xdl"\n'
                        'library_roots=["stdlib"]\n[tests]\nsuite="short.jsonl"\n')

    def run(compiler, create):
        request = build(manifest, compiler, cache=cache, write_lock=create, locked=not create)
        hot = build(manifest, compiler, cache=cache, locked=True)
        cold = build(manifest, compiler, locked=True)
        require(request.artifacts == hot.artifacts == cold.artifacts, "artifact mismatch")
        unit = hot.report["units"]["@root"]
        require(unit["state"] == "reused" and "notices" not in unit, "cold or noisy")
        require(cold.report["units"]["@root"] == dict(unit, state="rebuilt"), "cache drift")
        return unit

    def stale(compiler):
        before = inventory(project), inventory(cache)
        for strict in (False, True):
            for directory in (None, cache):
                try:
                    build(manifest, compiler, cache=directory, locked=strict)
                except ProjectError as exc:
                    require(exc.code == "E_LOCK", str(exc))
                else:
                    raise ValueError("stale lock accepted")
                require(before == (inventory(project), inventory(cache)), "rejection changed state")

    pin = json.loads((ROOT / "experiments/patch_release/build.json").read_text())
    require(digest(kit / "xdl") == pin["package"]["compiler"], "wrong baseline")
    copytree(kit / "stdlib", project / "stdlib")
    previous = run(kit / "xdl", True)
    saved = lock.read_bytes()
    (project / "stdlib").rename(work / "old")
    copytree(ROOT / "stdlib", project / "stdlib")
    source = project / "LimitStage.xdl"
    previous_text = source.read_text()
    source.write_text(previous_text.replace("Q.XNarrow", "Q.narrow")
                      .replace("Q.XExtend", "Q.extend").replace("flow.XStored", "flow.stored"))
    stale(current)
    updated = run(current, True)
    require(lock.read_bytes() != saved and previous["key"] != updated["key"], "no update")
    require(previous["sha256"]["signature"] == updated["sha256"]["signature"], "signature")
    require(previous["traces"] == updated["traces"], "trace mismatch")
    trace = updated["traces"]["suite"]
    require(trace["engine"] == "interpreter" and trace["samples"] == trace["checked"] == 10,
            "missing checked samples")
    (project / "stdlib").rename(work / "updated")
    (work / "old").rename(project / "stdlib")
    source.write_text(previous_text)
    stale(kit / "xdl")
    lock.write_bytes(saved)
    require(run(kit / "xdl", False) == previous, "rollback drift")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", type=Path, default=ROOT / "target/v101/revised/published-download/kit")
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xdl")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(Path(tmp), args.kit.resolve(), args.compiler.resolve())
    print("LimitStage: cold/hot upgrade and rollback, 8 stale-lock rejections")
