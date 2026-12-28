"""Keep the actual four exports, raw/mapped cells, pin traces and write guards."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

from ..r8.hardware import faults, guards, remap, runner
from . import load, require, save


def check_target(out, project, target):
    info = runner.synthesize(out, project["graph"], target)
    folder = out / target
    info["guards"] = guards.audit(load(folder / "raw.json")["modules"], target)
    for phase in ("raw", "mapped"):
        trace, observed, cost = runner.play(out, target, phase)
        (folder / (phase+".txt")).write_text(trace)
        info[phase] = dict(**cost, sha256=observed["trace_sha256"])
    return info


def verify(compiler, out):
    tools = runner.tools(compiler)
    project = runner.project(out, compiler)
    reset = remap.controls(load(out / "map.json")["definitions"])
    with ThreadPoolExecutor(max_workers=5) as pool:
        negative = pool.submit(faults.negative, compiler)
        jobs = {key: pool.submit(check_target, out, project, key) for key in runner.FILES}
        negative = negative.result()
        targets = {key: future.result() for key, future in jobs.items()}
    reference = (out / "sv/raw.txt").read_text()
    observed = runner.inspect(reference)
    require(negative["reference"] == observed and negative["verilog"] == project["exports"]["v"]["sha256"]
            and negative["compiler"] == tools["compiler_sha256"], "different external fault inputs")
    for target in targets:
        for phase in ("raw", "mapped"):
            runner.agree(reference, (out / target / (phase+".txt")).read_text(), f"{target}.{phase}")
    require(runner.tools(compiler) == tools, "binary changed during hardware run")
    bench = sha256(runner.testbench().encode()).hexdigest()
    return dict(project=project, tools=tools, targets=targets, observed=observed, reset=reset,
                bench_sha256=bench, negative=negative)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    result = verify(args.compiler.resolve(strict=True), args.out.resolve())
    save(args.out / "results.json", result)


if __name__ == "__main__":
    main()
