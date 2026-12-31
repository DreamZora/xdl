"""Run a locked arithmetic mapping with an independent post-map event oracle."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys

from xumi_tools.coverage import require
from xumi_tools.project.manifest import digest
from ..evidence import read_bytes, read_json
from ..stage59source.__main__ import MODEL, ROWS, events, vectors

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PACKAGE = ROOT / "extensions/ice40/product"
REVISION = "06d2a175080cf209154d982dfc5ef9c246f1fa61896066ab4d11d400cdb08948"
SOURCES = {"explicit": "examples/stage59/Product.xum", "packed": "experiments/stage59packed/Product.xum"}


def stage_sources(root):
    # The path relative to the compiler's working directory survives as Yosys src.
    root.mkdir()
    for source in SOURCES.values():
        path = root / source
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(read_bytes(REVISION, Path(source).with_suffix(".xdl")))


def call(*args, status=0, error=None, cwd=ROOT):
    proc = subprocess.run(args, cwd=cwd, env=dict(os.environ, PYTHONPATH=str(ROOT)),
                          capture_output=True, text=True, timeout=180)
    require(proc.returncode == status, f"{args[0]}: {proc.returncode} {proc.stderr[-512:]}")
    if error:
        require(error in proc.stderr and not proc.stdout, (error, proc.stderr[-512:]))
        return
    return json.loads(proc.stdout)


def prepare(work, signed, depth):
    work.mkdir()
    plan = dict(format="xumi-replay-v1", top="Product", inputs=dict(clk=1, rst=1, a=8, b=8),
                outputs=dict(result=16), events=3*ROWS+2, warmup=1, clocks=dict(clk="rising"),
                cells=dict(SB_DFFSR=32, SB_DFF=depth*16, SB_MAC16=1), links=[],
                model=dict(sources=["cells_sim.v"], defines=["NO_ICE40_DEFAULT_ASSIGNMENTS"],
                           files={"cells_sim.v": MODEL}))
    (work/"plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    with (work/"events.jsonl").open("w") as dst:
        for i, (clk, rst, a, b, output) in enumerate(events(list(vectors(signed, depth)))):
            row = dict(inputs=dict(clk=clk, rst=int(rst), a=a, b=b))
            if i:
                row["expect"] = dict(result=output)
            print(json.dumps(row, separators=(",", ":")), file=dst)


def exercise(args, name, mode, depth):
    case = f"{name}-{mode}-{depth}"
    work = args.out / case
    prepare(work, mode == 2, depth)
    script = [sys.executable, "-m", "xumi_tools", "extensions", "--extension", PACKAGE,
              "--locked", args.out/"lock", "--run", "ice40.product:external", "--",
              SOURCES[name], "-P", f"MODE={mode}", "-P", f"STAGES={depth}", "--compiler", args.compiler]
    folder = work / "delivery"
    options = ["--replay", work/"plan.json", "--vectors", work/"events.jsonl", "--model-root", args.model_root]
    result = call(*script, "--out", folder, *options, cwd=args.inputs)
    record = json.loads((folder/"replay.json").read_bytes())
    require(result["functional_replay"] == record["functional_replay"] == record["status"] == "passed"
            and result["artifacts"]["replay.json"] == digest(folder/"replay.json")
            and result["artifacts"]["mapped.json"] == record["inputs"]["netlist"]
            and record["inputs"]["vectors"] == digest(work/"events.jsonl")
            and record["inputs"]["contract"] == digest(work/"plan.json")
            and record["clocks"]["clk"]["checked"] == ROWS and record["events"] == 3*ROWS+2
            and record["checked"] == 3*ROWS+1 and not record["mismatches"] and record["first"] is None
            and record["timing"] == result["timing"] == record["pins"]["status"] == "not_run", case)
    require(result == call(*script, "--out", folder, *options, "--check", cwd=args.inputs),
            "non-reproducible delivery")
    return case, dict(source=digest(args.inputs / SOURCES[name]), script=result["script"], replay=record)


def faults(args):
    work = args.out/"packed-1-2"
    inputs = [sys.executable, "-m", "xumi_tools", "replay", work/"plan.json",
              "--model-root", args.model_root, "--vectors", work/"events.jsonl", "--netlist"]
    # Same shape and cell count, different sign interpretation. The same A/B
    # values produce the first wrong product before the exhaustive sweep.
    other = args.out / "packed-2-2/delivery/mapped.json"
    wrong = call(*inputs, other, status=1)
    require(wrong["functional_replay"] == "failed" and wrong["pins"]["status"] == "not_run"
            and wrong["checked"] == 3*ROWS+1, "missed signedness")
    mismatches = []
    for i, (a, b) in enumerate(zip(events(list(vectors(False, 2))),
                                  events(list(vectors(True, 2))), strict=True), 1):
        require(a[:-1] == b[:-1], "different stimuli")
        if a[-1] != b[-1]:
            mismatches.append((i, a[-1], b[-1]))
    i, want, got = mismatches[0]
    require(wrong["first"] == dict(event=i, port="result", expected=f"{want:016b}", actual=f"{got:016b}")
            and wrong["mismatches"] == len(mismatches), "wrong first or count")
    # Rebuild the actual failing flow, including its successful final check.
    subprocess.run(["yosys", "-qp", "read_rtlil delivery/design.il; synth_ice40 -device u -top Product -dsp; "
                    "check -assert; write_json zero.json"], cwd=work, check=True, timeout=120)
    bad = work / "zero.json"
    module = json.loads(bad.read_bytes())["modules"]["Product"]
    require(not module["cells"] and module["ports"]["result"]["bits"] == ["0"]*16, "changed F39")
    call(*inputs, bad, status=2, error="mapped cell inventory mismatch")
    return dict(signed_first=wrong["first"], signed_mismatches=wrong["mismatches"],
                zero="rejected_before_simulation")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--model-root", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    args.compiler = args.compiler.resolve(strict=True)
    args.model_root = args.model_root.resolve(strict=True)
    args.out = args.out.resolve()
    args.out.mkdir(parents=True)
    args.inputs = args.out / "inputs"
    stage_sources(args.inputs)
    subprocess.run([args.compiler, "--extension", PACKAGE, "--emit", "extension-lock",
                    "-o", args.out/"lock"], cwd=args.inputs, check=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(exercise, args, name, mode, depth)
                for name in SOURCES for mode in (1, 2) for depth in (2, 3)]
        cases = dict(job.result() for job in jobs)
    report = dict(cases=cases, faults=faults(args), compiler=digest(args.compiler),
                  package=digest(PACKAGE/"package.toml"))
    (args.out/"results.json").write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    if args.compare:
        prior = read_json(REVISION, "experiments/stage60/results.json")
        require(dict(prior, compiler=report["compiler"]) == report, "changed arithmetic replay")
    print(f"{len(cases)} rebuilt cases, {ROWS} captures each", report["faults"])


if __name__ == "__main__":
    main()
