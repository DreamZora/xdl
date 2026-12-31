"""Exercise installed sources, V1, dependency locks and rollback from private 1.0.1."""
from itertools import product
import json
from pathlib import Path
from shutil import copyfile, copytree
import subprocess
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import ProjectError, build, digest
from experiments.patch_migration import POINTS, samples, vectors
from experiments.patch_migration.__main__ import call, signature
from experiments.stage76 import inventory

NAMES = {"XStored": "stored", "XExtend": "extend", "XNarrow": "narrow"}
TOP = "LimitStage.xdl"


def components(exe, kit, *, renamed):
    """Compare all old parameter points and physical pins, not just the defaults."""
    pins = {}
    count = 0
    for name, points in POINTS.items():
        actual = NAMES[name] if renamed else name
        path = kit / "stdlib/std" / f"{actual}.xdl"
        pins[name] = []
        for point in points:
            args = [exe, path, *(part for k, v in point.items() for part in ("-P", f"{k}={v}"))]
            info = signature(args)
            require(info.pop("module") == actual and info["parameters"] == point, "specialization")
            pins[name].append(info)
            rows = list(vectors(name, point["W"]))
            data = b"".join(json.dumps(row).encode() + b"\n" for row in rows)
            reply = call(*args, "--sim", "-", stdin=data)
            require(list(map(json.loads, reply.splitlines())) == samples(rows), (name, point))
            count += len(rows)
    return pins, count


def session(exe, work, error=None):
    request = dict(version=1, top=TOP, library_roots=["stdlib"], sim="short.jsonl", stream_trace=True)
    result = subprocess.run([exe, "--session-v1"], cwd=work, input=json.dumps(request) + "\n",
                            capture_output=True, text=True, timeout=30)
    reply = json.loads(result.stdout)
    require(result.returncode == int(error is not None) and reply["ok"] == (error is None), reply)
    if not error:
        rows = list(map(json.loads, (work / "short.jsonl").read_text().splitlines()))
        require(len(rows) == 10 and reply["trace"] == samples(rows), "consumer trace")
        return dict(checked=10)
    diag = reply["diagnostic"]
    require(diag["code"] == error, diag)
    return diag


def matrix(work, old, new):
    """Use the same relative file names for user-facing diagnostic comparisons."""
    results = {}
    top = work / TOP
    for root_name, kit in (("old", old), ("new", new)):
        copytree(kit / "stdlib", work / "stdlib")
        for src_name, caller in (("old", old), ("new", new)):
            copyfile(caller / "examples/std" / TOP, top)
            for name, compiler in (("old", old), ("new", new)):
                error = None
                if root_name != src_name:
                    error = "E_VISIBILITY"
                elif name == "old" and root_name == "new":
                    error = "E_CONSTRAINT"
                case = f"compiler-{name}.root-{root_name}.caller-{src_name}"
                record = session(compiler / "xdl", work, error)
                if error:
                    pos = record["primary"]
                    target = (pos["file"], pos["line"], pos["column"])
                    expected = (TOP, 11, 22) if error == "E_VISIBILITY" else ("stdlib/std/narrow.xdl", 5, 3)
                    require(target == expected and record["instance"] == "LimitStage.limit", record)
                results[case] = record
        copyfile(kit / "examples/std" / TOP, top)
        top.write_text(top.read_text().replace("ready_out = ready_out", "ready_out = data_in"))
        diag = session(kit / "xdl", work, "E_TYPE")
        require(diag["primary"] == dict(file=TOP, line=13, column=72, end_column=79)
                and diag["instance"] == "LimitStage.slot" and "expected Bit, got Uint(9)" in diag["message"]
                and diag["secondary"]["file"] == f"stdlib/std/{'stored' if kit == new else 'XStored'}.xdl",
                diag)
        results[f"width-{root_name}"] = diag
        (work / "stdlib").rename(work.parent / root_name)
    return results


def trial(manifest, cache, compiler, kit, *, create=False, reused=False):
    exe = compiler / "xdl"
    first = build(manifest, exe, cache=cache, write_lock=create, locked=not create)
    hot = build(manifest, exe, cache=cache, locked=True)
    cold = build(manifest, exe, locked=True)
    unit = cold.report["units"]["@root"]
    for result, state in ((first, "reused" if reused else "rebuilt"), (hot, "reused"), (cold, "rebuilt")):
        require(result.report["compiler_sha256"] == digest(exe) and result.artifacts == cold.artifacts
                and result.report["units"]["@root"] == dict(unit, state=state), "cache drift")
    trace = unit["traces"]["suite"]
    require(trace["engine"] == "interpreter" and trace["samples"] == trace["checked"] == 10, trace)
    lock = manifest.with_suffix(".lock")
    pinned = json.loads(lock.read_bytes())
    require(pinned["library_roots"] == ["stdlib"] and set(pinned["libraries"]) == {"std.flow", "std.numeric"}
            and all(meta["sha256"] == digest(kit / path) for path, meta in pinned["imports"].items()),
            "incorrect dependency lock")
    return dict(lock=digest(lock), key=unit["key"], files=unit["instantiated"],
                imports=sorted(pinned["imports"]), trace=trace, outputs=unit["sha256"])


def reject(manifest, cache, exe):
    before = inventory(manifest.parent), inventory(cache)
    results = {}
    for strict, warm in product((False, True), repeat=2):
        try:
            build(manifest, exe, cache=cache if warm else None, locked=strict)
        except ProjectError as exc:
            require(exc.code == "E_LOCK" and exc.context["changed"] == ["imports", "stdlib/std/XExtend.xdl"],
                    str(exc))
            label = ("locked" if strict else "default") + ("-hot" if warm else "-cold")
            results[label] = dict(code=exc.code, **exc.context)
        else:
            raise ValueError("accepted an incompatible lock")
        require(before == (inventory(manifest.parent), inventory(cache)), "stale build mutated inputs")
    return results


def run(old: Path, new: Path) -> dict:
    old, new = old.resolve(), new.resolve()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        work, cache = root / "副本 A", root / "cache"
        work.mkdir()
        manifest, lock = work / "xdl.toml", work / "xdl.lock"
        manifest.write_text('version=1\ntop="LimitStage"\nsource="LimitStage.xdl"\n'
                            'library_roots=["stdlib"]\n[tests]\nsuite="short.jsonl"\n')
        stimuli = copyfile(old / "examples/std/short.jsonl", work / "short.jsonl")
        require(stimuli.read_bytes() == (new / "examples/std/short.jsonl").read_bytes(), "changed vectors")
        cases = matrix(work, old, new)

        def select(kit, name):
            (root / name).rename(work / "stdlib")
            copyfile(kit / "examples/std" / TOP, work / TOP)

        select(old, "old")
        baseline = components(old / "xdl", old, renamed=False)
        before = trial(manifest, cache, old, old, create=True)
        snapshot, original = inventory(work), lock.read_bytes()
        compiler_only = trial(manifest, cache, new, old)
        require(components(new / "xdl", old, renamed=False) == baseline, "old root compatibility")
        require(compiler_only["lock"] == before["lock"] and compiler_only["key"] != before["key"],
                "changing compiler should retain the lock but replace the cache key")

        (work / "stdlib").rename(root / "old")
        select(new, "new")
        upgrade = reject(manifest, cache, new / "xdl")
        after = trial(manifest, cache, new, new, create=True)
        require(components(new / "xdl", new, renamed=True) == baseline, "renamed pins or behavior")
        require(after["files"] == sorted([TOP, *(f"stdlib/std/{v}.xdl" for v in NAMES.values())])
                and "stdlib/std/round_even.xdl" in after["imports"], "wrong selected members")
        require(len({row["key"] for row in (before, compiler_only, after)}) == 3, "stale cache")
        for record in (compiler_only, after):
            require(record["trace"] == before["trace"]
                    and record["outputs"]["signature"] == before["outputs"]["signature"], "interface drift")

        (work / "stdlib").rename(root / "new")
        select(old, "old")
        downgrade = reject(manifest, cache, old / "xdl")
        for errors, actual, expected in ((upgrade, before, after), (downgrade, after, before)):
            require(all(row["actual"] == actual["lock"] and row["expected"] == expected["lock"]
                        for row in errors.values()), "lock fingerprint mismatch")
        lock.write_bytes(original)
        require(trial(manifest, cache, old, old, reused=True) == before and inventory(work) == snapshot,
                "rollback drift")
        require(components(old / "xdl", old, renamed=False) == baseline, "rollback behavior")
        return dict(points=sum(map(len, POINTS.values())), samples_per_phase=baseline[1],
                    components=NAMES, cases=cases, old=before, compiler_only=compiler_only, new=after,
                    upgrade=upgrade, downgrade=downgrade, restored=True)
