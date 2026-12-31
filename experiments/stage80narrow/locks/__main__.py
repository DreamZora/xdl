"""Reproduce upgrade, stale dependency rejection, relocking and rollback."""
import argparse
import json
from pathlib import Path
import shutil

from xumi_tools.coverage import require
from xumi_tools.project import digest, encoded
from ...stage76 import inventory
from ...stage76.__main__ import identify
from . import FILES, HERE, LIB, ROOT, SOURCE, TOP, UNUSED, WIDTHS, install, stale, trial

RC1 = "3ce5676c5fca6ea6b6458741b53cf58985a843a4c4d7447a9ca09dbcdca2b32a"


def run(old, compiler, out):
    out.mkdir(parents=True)
    previous = identify(old, "1.0.0-rc.1", False)
    require(previous["compiler"] == RC1, "wrong release kit")
    require(digest(compiler) != RC1, "expected a distinct development binary")
    saved = out/"old"
    cache = out/"cache"
    report = dict(rc1=previous, compiler=digest(compiler), top=digest(HERE/TOP), states={})
    for phase in ("old", "升级 A", "fresh", "rollback"):
        work = out/phase
        legacy = phase in ("old", "rollback")
        create = phase in ("old", "fresh")
        exe = old if legacy else compiler
        if create:
            work.mkdir()
            shutil.copyfile(HERE/TOP, work/TOP)
        else:
            shutil.copytree(saved, work)
        install(work, old.parent if legacy else ROOT)
        cases = {}
        states = []
        for w in WIDTHS:
            cases[str(w)], state = trial(work, exe, cache, w, create=create and w == WIDTHS[0])
            states.append(state)
        require(states == ["rebuilt" if phase in ("old", "升级 A") else "reused"]*3,
                f"{phase}: wrong cache history")
        report["states"][phase] = states
        lock = work/"xdl.lock"
        if phase == "old":
            baseline = inventory(saved)
            report.update(lock=digest(lock), cases=cases,
                          sources={name: baseline[name] for name in FILES})
            require(set(json.loads(lock.read_bytes())["imports"]) == set(FILES), "incomplete lock")
        require(inventory(work) == baseline and report["cases"] == cases, f"{phase}: changed inputs or results")
        if phase == "升级 A":
            report["faults"] = challenge(work, compiler, cache, report["cases"]["9"])
    require(inventory(saved) == baseline and digest(compiler) == report["compiler"]
            and identify(old, "1.0.0-rc.1", False) == previous, "changed inputs")
    return report


def challenge(work, exe, cache, first):
    current = (work/SOURCE).read_bytes()
    wrong = current.replace(b"drive saturated = overflow ? bound : tail", b"drive saturated = tail")
    require(current != wrong, "missing fault")
    failures = {name: stale(work, exe, cache, name, wrong if name == SOURCE else
                            (work/name).read_bytes()+b"\n") for name in (LIB, SOURCE, UNUSED)}
    modified = work.parent/"changed"
    shutil.copytree(work, modified)
    (modified/SOURCE).write_bytes(wrong)
    changed, state = trial(modified, exe, cache, 9, create=True, faulty=True)
    require(state == "rebuilt" and digest(modified/"xdl.lock") != digest(work/"xdl.lock")
            and changed["signature"] == first["signature"]
            and changed["trace"] != first["trace"] and changed["artifacts"] != first["artifacts"],
            "edit did not invalidate cached logic")
    reverse = stale(modified, exe, cache, SOURCE, current)
    restored, state = trial(work, exe, cache, 9)
    require(state == "reused" and restored == first, "failed restore")
    return dict(stale=failures, reverse=reverse, changed=changed, lock=digest(modified/"xdl.lock"),
                restore=state)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--old", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.old.resolve(strict=True), args.compiler.resolve(strict=True), args.out.resolve())
    (args.out/"results.json").write_bytes(encoded(result))
    print(result["states"], result["faults"]["stale"])
