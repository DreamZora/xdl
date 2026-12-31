"""Compare full-size N5 shape migrations and repair a stale result-bank binding."""
from argparse import ArgumentParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.compile_time.integration.design import TOP, materialize
from experiments.stage78lang import require
from experiments.stage102.tensor.edits import rejected, replace
from experiments.stage102.tensor.hardware import export
from experiments.stage102.tensor.project import FORMATS, build, census, simulate
from experiments.stage102.tensor.reference import JOBS, trace


def shape(work, args, job, version):
    """Check the actual mesh specialization against an independent slice partition."""
    defs = json.loads(build(work, args, "--emit", "ir"))["definitions"]
    top = defs["engine"]
    public = job.params
    if version != "original":
        del public["X"], public["Y"]
    require(top["parameters"] == top["signature"]["parameters"] == public, public)
    require(len(top["signature"]["constraints"]) == (4 if version == "original" else 0), version)

    def child(name):
        return defs[top["instances"][name]["definition"]]["parameters"]

    rows = [range(job.m)[i:i + job.rows] for i in range(0, job.m, job.rows)]
    cols = [range(job.n)[i:i + job.cols] for i in range(0, job.n, job.cols)]
    mesh = child("mesh")
    require(mesh == dict(R=job.rows, C=job.cols, HR=len(rows[-1]), HC=len(cols[-1])), mesh)
    require(child("store") == dict(B=job.banks, U=job.unit, D=len(rows)*job.n), child("store"))
    return dict(row_tiles=len(rows), column_tiles=len(cols), mesh=mesh, store=child("store"))


def full(work, compiler, job):
    case = trace(job)
    expected_logic, evidence, lines = {}, {}, {}
    for version in ("original", "derived", "function"):
        directory = work / version
        args = materialize(directory, compiler, job, version)
        stats = census(directory, args, job, case)
        lines[version] = stats.pop("user_lines")
        result = dict(shape=shape(directory, args, job, version), hierarchy=stats,
                      simulation=simulate(directory, args, job, case, compare_image=True))
        if version == "original":
            evidence = result
        else:
            require(evidence == result, (version, result))
        for fmt in FORMATS:
            logic = build(directory, args, "--no-source-comments", "--emit", fmt)
            require(expected_logic.setdefault(fmt, logic) == logic, (version, fmt))
    return dict(**evidence, user_lines=lines,
                identical_bytes={fmt: len(body.encode()) for fmt, body in expected_logic.items()})


def rename(work, compiler, job):
    """Migrate the private formula and change one port in a different package."""
    case = trace(job)
    args = materialize(work, compiler, job, "function")
    paths = export(work, args)
    result = dict(shape=shape(work, args, job, "function"))
    with replace(work / "spill/tensor/image.xum", "row_data", "stripe", count=2):
        error = rejected(work, args, "E_PORT", "row_data", "--emit", "ir")
        with replace(work / TOP, "row_data", "stripe") as line:
            require(error.startswith(f"{TOP}:{line}:13:") and "engine.store" in error, error)
            result["missed_caller"] = error
            result["stale"] = rejected(work, args, "E_STALE_MAP", TOP,
                                       "--verify-map", paths["netmap"])
            result["edited"] = simulate(work, args, job, case)["samples"]
            for fmt in ("v", "sv"):
                require(".stripe(" in build(work, args, "--emit", fmt), fmt)
    for target, path in paths.items():
        require(build(work, args, "--emit", target) == (work / path).read_text(), target)
    result["rollback"] = simulate(work, args, job, case)["samples"]
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    compiler = parser.parse_args().compiler.resolve(strict=True)
    results = {}
    for name, job in JOBS.items():
        with TemporaryDirectory() as tmp:
            run = full if name.startswith("n5") else rename
            results[name] = run(Path(tmp), compiler, job)
    print(json.dumps(results, indent=2, sort_keys=True))
