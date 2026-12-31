"""Run the actual native project CLI in a writable, offline, Python-free sandbox."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import RUNTIME
from experiments.stage54perf.fixture import PACKAGES, sources
from xumi_tools.project import build

CAPTURE = Path("experiments/stage86projects/workspace")
PIPE = Path("examples/stage10")
ALL = {"@root", "measure", "events"}


def isolated(work, exe, static):
    cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--clearenv"]
    for name in (() if static else RUNTIME):
        file = Path("/lib/x86_64-linux-gnu") / name
        dest = "/lib64/" + name if name.startswith("ld-") else file
        cmd += ["--ro-bind", file.resolve(strict=True), dest]
    cmd += ["--ro-bind", exe, "/xumi", "--bind", work, "/data", "--chdir", "/data",
            "/xumi", "project"]

    def run(*args, error=None):
        out = subprocess.run([*cmd, *args], timeout=90, capture_output=True)
        if error is not None:
            assert out.returncode == 1 and not out.stdout, out
            failure = json.loads(out.stderr)
            assert failure["code"] == error, failure
            return failure
        assert out.returncode == 0 and not out.stderr, out
        if "--emit" in args and args[-1] in ("sv", "v"):
            return out.stdout.decode()
        return json.loads(out.stdout)

    return run


def states(report, rebuilt):
    assert set(report["units"]) == ALL
    for name, unit in report["units"].items():
        assert unit["state"] == ("rebuilt" if name in rebuilt else "reused"), report


def same_as_previous(exe, path, report, **kwargs):
    # The host independently runs the previous driver. Its inputs and results
    # are never mounted as prerequisites of the first native build.
    old = build(path, exe, locked=True, **kwargs)
    for key, value in old.report.items():
        assert value == report[key], (path, key)
    return old.artifacts


def capture(work, run, exe):
    app = shutil.copytree(CAPTURE, work / "record")
    manifest = app / "xumi.toml"
    # At threshold 32, drop sample 31, capture 32 with sequence number 1,
    # hold it through backpressure, then deliver and replace it in one cycle.
    vectors = [
        (1, 0, 0, 0, 1, 0, 0, 0),
        (0, 1, 31, 0, 1, 0, 0, 1),
        (0, 1, 32, 0, 0, 1, 1312, 2),
        (0, 1, 90, 0, 0, 1, 1312, 2),
        (0, 1, 90, 1, 1, 1, 2394, 3),
        (0, 0, 0, 1, 1, 0, 0, 3),
    ]
    rows = [dict(inputs=dict(rst=r, valid_in=v, sample=s, profile=1, ready_out=a),
                 expect=dict(ready_in=i, valid_out=o, record_out=d, position=p))
            for r, v, s, a, i, o, d, p in vectors]
    (app / "six.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    with manifest.open("a") as f:
        f.write('\n[tests]\nthreshold = "six.jsonl"\n')
    cmd = ["record/xumi.toml", "--cache", "cache"]
    before = run(*cmd, "--locked")
    states(before, ALL)
    assert before["units"]["@root"]["traces"]["threshold"]["checked"] == 6
    states(run(*cmd), set())
    old = same_as_previous(exe, manifest, before)
    for emit in ("sv", "v", "ir", "signature", "timing"):
        assert run(*cmd, "--emit", emit) == old[emit], emit
    assert set(run(*cmd, "--unit", "measure")["units"]) == {"measure"}

    limits = app / "measure/limits.hex"
    lock = app / "xumi.lock"
    initial = lock.read_bytes()
    entries = set((work / "cache").iterdir())
    limits.write_text("00\n21\n7f\nff\n")
    assert "LIMITS" in run(*cmd, error="E_LOCK")["changed"]
    fault = run(*cmd, "--write-lock", error="E_MISMATCH")
    event = fault["diagnostic"]["event"]
    assert (event["index"], event["signal"], event["expected"], event["actual"]) == (3, "ready_in", 0, 1)
    assert lock.read_bytes() == initial and set((work / "cache").iterdir()) == entries
    limits.write_text("00\n20\n7f\nfe\n")
    image = run(*cmd, "--write-lock")
    states(image, {"measure", "@root"})
    assert image["units"]["measure"]["sha256"]["ir"] != before["units"]["measure"]["sha256"]["ir"]

    primary = app / "measure/lib/signal"
    alternate = app / "measure/extra/signal"
    shutil.copytree(primary, alternate)
    run(*cmd, "--write-lock", error="E_LIBRARY")
    primary.rename(app / "unselected")
    run(*cmd, error="E_LOCK")
    rebound = run(*cmd, "--write-lock")
    states(rebound, {"measure", "@root"})
    assert rebound["libraries"]["signal.level"] == "measure/extra/signal/level.xum"
    assert run("record/xumi.toml", "--locked")["units"]["@root"]["sha256"] == rebound["units"]["@root"]["sha256"]
    states(run(*cmd, "--locked"), set())
    return dict(checked=6, mismatch=event, recovered=True)


def target(work, run, exe):
    pipe = work / "pipe"
    pipe.mkdir()
    for name in ("xumi.toml", "PipeAdd.xum", "p10.xumt", "ports.xumt", "events.jsonl", "hold.jsonl",
                 "sg13g2.toml", "opensta.toml", "cells.toml", "p1.xumt"):
        shutil.copyfile(PIPE / name, pipe / name)
    cmd = ["pipe/xumi.toml", "--events"]
    report = run(*cmd, "--write-lock")
    assert report["lock"]["target"]["selected"]["device"] == "ihp-sg13g2"
    traces = report["units"]["@root"]["traces"]
    assert traces["events"]["checked"] == 6 and traces["hold"]["checked"] == 11
    same_as_previous(exe, pipe / "xumi.toml", report, events=True)
    (pipe / "p1.xumt").write_text("edited")
    run(*cmd, "--locked", error="E_LOCK")
    shutil.copyfile(PIPE / "p1.xumt", pipe / "p1.xumt")
    assert run(*cmd, "--locked") == report
    return dict(events=6, hold=11, recovered=True)


def extension(work, run, exe):
    bench = work / "multiply"
    bench.mkdir()
    sources(bench, True)
    for name in ("long.jsonl", "changed.jsonl"):
        (bench / name).unlink()
    manifest = bench / "xumi.toml"
    manifest.write_text(f'extensions={{local="{PACKAGES[0]}"}}\nversion=1\ntop="Product"\n'
                        'source="Product.xum"\n[tests]\nshort="base.jsonl"\n')
    top = bench / "Product.xum"
    good = top.read_text().replace("bench.exec.ops", "local.ops")
    top.write_text(good)
    cmd = ["multiply/xumi.toml"]
    report = run(*cmd, "--write-lock")
    assert report["extensions"]["roots"] == {"local": "bench.exec"}
    assert report["units"]["@root"]["traces"]["short"]["checked"] == 8
    same_as_previous(exe, manifest, report)
    top.write_text("import bench.base.ops as Private\n" + good)
    run(*cmd, "--write-lock", error="E_EXTENSION")
    top.write_text(good)
    assert run(*cmd, "--locked") == report
    return dict(checked=8, recovered=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("compiler", type=Path)
    cli.add_argument("--static", action="store_true", help="mount no runtime libraries")
    args = cli.parse_args()
    exe = args.compiler.resolve(strict=True)
    results = {}
    for case in (capture, target, extension):
        with TemporaryDirectory(prefix="xumi project ") as temp:
            root = Path(temp)
            results[case.__name__] = case(root, isolated(root, exe, args.static), exe)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
