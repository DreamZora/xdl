"""Exercise lock relocation, call scope and recovery from invalid uses."""
import json
import subprocess
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import require
from experiments.stage92.sharing.__main__ import cold, hot
from experiments.stage93.boundary.__main__ import edits
from xumi_tools.project import build
from . import DECODER, TIMER, TOP, changes


def relocate(work, compiler, roots):
    # Copy only declared libraries, root, manifest, lock and checked inputs.
    with TemporaryDirectory() as tmp:
        dst = Path(tmp) / "moved project"
        dst.mkdir()
        for path in (TOP, "xumi.toml", "xumi.lock", "stim.jsonl"):
            copyfile(work / path, dst / path)
        for path in roots:
            copytree(work / path, dst / path)
        original = build(work / "xumi.toml", compiler, locked=True)
        moved = build(dst / "xumi.toml", compiler, locked=True)
        require(moved.artifacts == original.artifacts, "relocation changed project outputs")
        require(moved.report["units"]["@root"]["traces"] == original.report["units"]["@root"]["traces"],
                "relocation changed the checked trace")


def isolated(work, compiler, roots, rows):
    """Check consumers on their own, without the paired observation top."""
    files = {}
    for module, pins, outputs in ((TIMER, ("rst", "advance"), ("phase", "pulse")),
                                  (DECODER, ("request", "addr"), ("permit", "final_word"))):
        with TemporaryDirectory() as tmp:
            dst = Path(tmp)
            src = Path(module).name
            copyfile(work / module, dst / src)
            dependencies = []
            expected = {src}
            if "common" in roots:
                copytree(work / "common", dst / "common")
                dependencies.append("common")
                expected.update(("common/blocks/compare.xum", "common/blocks/bound.xum"))
            samples = []
            for row in rows:
                sample = dict(inputs={k: row["inputs"][k] for k in pins},
                              expect={k: row["expect"][k] for k in outputs})
                if module == TIMER and "before" in row:
                    sample["before"] = {k: row["before"][k] for k in outputs}
                samples.append(sample)
            (dst / "pins.jsonl").write_text("".join(json.dumps(row) + "\n" for row in samples))
            response = cold(compiler, dst, dict(version=1, top=src, emit=["source-graph"],
                                                 library_roots=dependencies, sim="pins.jsonl"))
            actual = {item["path"] for item in response["artifacts"]["source-graph"]["files"]}
            require(actual == expected and response["trace"][-1]["checked"] == len(rows),
                    (expected, actual))
            files[src] = sorted(actual)
    return files


def faults(kind):
    yield "no_root", [], {"library_roots": []}, "E_IMPORT", TOP
    if kind == "explicit":
        # Keep the previous legal limits on a real source upgrade. In the
        # second case repair only the timer and leave the decoder pinned to 12.
        yield "stale_period", changes(kind, False), {}, "E_CONSTRAINT", TOP
        yield "stale_capacity", changes(kind, True), {"params": {"PERIOD": 12}}, "E_CONSTRAINT", TOP
    if kind == "owner":
        yield "override", [], {"params": {"PERIOD": 9}}, "E_PARAM", TOP
        change = (TIMER, "reg current: uint[W]", "reg current: uint[boundary(1, 2)]")
        yield "read_parent_function", [change], {}, "E_CALL", TIMER
    if kind == "local":
        change = (TOP, "N = T,", "N = boundary(T, Q),")
        yield "read_child_function", [change], {}, "E_CONST", TOP
        change = (TIMER, "boundary(N, Q)", "boundary(N, 0)")
        yield "zero_quantum", [change], {}, "E_PARAM", TIMER
    if kind == "module":
        yield "missing_transitive", [], {"library_roots": ["lib"]}, "E_IMPORT", DECODER
        change = (DECODER, "drive permit =", "let z: uint[check.last] = 0\n    drive permit =")
        yield "signal_as_width", [change], {}, "E_CONST", DECODER
        change = (DECODER, "W = W]", "W = boundary(N, Q)]")
        yield "read_library_function", [change], {}, "E_CONST", DECODER


def recover(work, compiler, roots, kind):
    base = dict(version=1, top=TOP, library_roots=roots, sim="stim.jsonl",
                emit=["source-graph", "v", "sv", "rtlil", "gates", "netmap"])
    expected = cold(compiler, work, base)
    results = {}
    with subprocess.Popen([compiler, "--session-v1"], cwd=work, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        require(hot(proc, base) == expected, "initial build")
        for name, patch, options, code, source in faults(kind):
            with edits(work, patch):
                req = {**base, **options}
                error = hot(proc, req)
                require(error == cold(compiler, work, req, ok=False), name)
                diag = error["diagnostic"]
                pos = diag["primary"]
                require(diag["code"] == code and pos["file"] == source, (name, diag))
                text = (work / source).read_text().splitlines()[pos["line"]-1]
                token = text[pos["column"]-1:pos["end_column"]-1]
                results[name] = dict(at=pos, code=code, token=token, instance=diag["instance"])
            restored = hot(proc, base)
            require(restored["trace"] == expected["trace"] and
                    restored["artifacts"] == expected["artifacts"], ("recovery", name))
            results[name]["plan_reused"] = restored["plan_reused"]
        proc.stdin.close()
        require(proc.wait(timeout=10) == 1, "unexpected exit after rejected requests")
    return results
