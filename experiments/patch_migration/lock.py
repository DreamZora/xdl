"""Replay the same explicit three-component consumer across both installed roots."""
from itertools import product
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import ProjectError, build, digest
from ..stage76 import inventory


def reject(manifest, exe, cache):
    """A stale lock must fail before mutating either the project or its cache."""
    saved = inventory(manifest.parent), inventory(cache)
    results = {}
    for strict, hot in product((False, True), repeat=2):
        try:
            build(manifest, exe, locked=strict, cache=cache if hot else None)
        except ProjectError as exc:
            require(exc.code == "E_LOCK" and exc.context["changed"] ==
                    ["imports", "stdlib/std/XCutReady.xdl"], str(exc))
            label = ("locked" if strict else "default") + ("-hot" if hot else "-cold")
            results[label] = dict(code=exc.code, **exc.context)
        else:
            raise ValueError("accepted an incompatible standard-library lock")
        require(saved == (inventory(manifest.parent), inventory(cache)), "stale build mutated inputs")
    return results


def run(old, new):
    with TemporaryDirectory() as name:
        root = Path(name)
        work, cache = root / "project", root / "cache"
        work.mkdir()
        manifest, lock = work / "xdl.toml", work / "xdl.lock"
        for entry in ("LimitStage.xdl", "short.jsonl"):
            copyfile(new / "examples/std" / entry, work / entry)
        manifest.write_text('version=1\ntop="LimitStage"\nsource="LimitStage.xdl"\n'
                            'library_roots=["stdlib"]\n[tests]\nsuite="short.jsonl"\n')
        sources = inventory(work)

        def trial(kit, create):
            exe = kit / "xdl"
            first = build(manifest, exe, cache=cache, write_lock=create, locked=not create)
            hot = build(manifest, exe, cache=cache, locked=True)
            cold = build(manifest, exe, locked=True)
            unit = cold.report["units"]["@root"]
            for result, state in ((first, "rebuilt" if create else "reused"),
                                  (hot, "reused"), (cold, "rebuilt")):
                require(result.report["compiler_sha256"] == digest(exe)
                        and result.artifacts == cold.artifacts
                        and result.report["units"]["@root"] == dict(unit, state=state), "cache drift")
            trace = unit["traces"]["suite"]
            require(trace["engine"] == "interpreter" and trace["samples"] == trace["checked"] == 10,
                    "missing checked samples")
            pinned = json.loads(lock.read_bytes())
            require(pinned["library_roots"] == ["stdlib"]
                    and set(pinned["libraries"]) == {"std.flow", "std.numeric"}, "wrong library roots")
            require(all(meta["sha256"] == digest(kit / rel) for rel, meta in pinned["imports"].items()),
                    "wrong installed dependency")
            return dict(compiler=digest(exe), key=unit["key"], lock=digest(lock), trace=trace,
                        imports=sorted(pinned["imports"]), outputs=unit["sha256"])

        copytree(old / "stdlib", work / "stdlib")
        before = trial(old, True)
        snapshot, saved = inventory(work), lock.read_bytes()
        (work / "stdlib").rename(root / "original")
        copytree(new / "stdlib", work / "stdlib")
        upgrade = reject(manifest, new / "xdl", cache)
        after = trial(new, True)
        require(before["trace"] == after["trace"] and before["outputs"]["signature"] ==
                after["outputs"]["signature"] and before["key"] != after["key"]
                and len(before["imports"]) == 7 and len(after["imports"]) == 5, "upgrade drift")
        (work / "stdlib").rename(root / "replacement")
        (root / "original").rename(work / "stdlib")
        downgrade = reject(manifest, old / "xdl", cache)
        for errors, actual, expected in ((upgrade, before, after), (downgrade, after, before)):
            require(all(row["actual"] == actual["lock"] and row["expected"] == expected["lock"]
                        for row in errors.values()), "wrong lock fingerprints")
        lock.write_bytes(saved)
        require(trial(old, False) == before and inventory(work) == snapshot, "rollback drift")
        return dict(sources=sources, old=before, new=after, upgrade=upgrade, downgrade=downgrade,
                    restored=True)
