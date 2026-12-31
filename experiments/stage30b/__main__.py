"""Compare three XFirstOne implementations, holding each tool flow constant."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from platform import python_version
from tempfile import TemporaryDirectory

from ..rtl_map.audit import require
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..stage22.project import audit, refusal
from ..stage22.runner import simulate
from .cases import load, plans, samples
from .hardware import FORMATS, REFERENCE, SYNTH, measure


def label(width, variant, bad):
    return f"{variant}/{width}" + ("/fault" if bad else "")


def check_limits(binary):
    results = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for variant, w in (("prefix", 129), ("tree", 64)):
            cmd, _, _ = load(work, binary, samples(65), variant, False)
            cmd[-1] = f"W={w}"
            results[variant] = refusal(work, cmd, "E_CONSTRAINT", "XFirstOne")
    return results


def trial(binary, quick, width, variant, bad):
    case = samples(width)
    with TemporaryDirectory(prefix="xumi-priority-") as temp:
        work = Path(temp)
        cmd, sources, fault = load(work, binary, case, variant, bad)
        meta = audit(work, cmd, case, "group", sources)
        vector_file = work / "vectors.jsonl"
        vector_file.write_text(vectors_text(case))
        result = dict(samples=len(case.vectors), vectors=digest(vector_file),
                      sources=sources, first_difference=fault,
                      interpreter=simulate(work, cmd, case, "interpreter", fault)["status"], outputs={})
        if not quick:
            for fmt in FORMATS:
                text = success(invoke(work, cmd, "--emit", fmt))
                tag = sha256(text.encode()).hexdigest()
                require(meta["outputs"][fmt]["sha256"] == tag, f"wrong output {fmt}")
                result["outputs"][fmt] = dict(sha256=tag, **measure(work, fmt, text, case, fault))
    return result


def run(binary, jobs, quick):
    tools = dict(compiler=digest(binary), version=version(binary, "--version"), python=python_version())
    if not quick:
        tools.update(iverilog=version("iverilog", "-V"), yosys=version("yosys", "-V"))

    def one(args):
        key = label(*args)
        try:
            return key, trial(binary, quick, *args)
        except Exception as exc:
            raise RuntimeError(f"{key}: {exc}") from exc

    result = dict(tools=tools, synthesis=SYNTH, reference=digest(REFERENCE),
                  quick=quick, refusals=check_limits(binary))
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        result["cases"] = dict(pool.map(one, plans()))
    require(tools["compiler"] == digest(binary) and result["reference"] == digest(REFERENCE),
            "compiler or reference changed during replay")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--json", type=Path)
    parser.add_argument("--quick", action="store_true", help="skip all hardware runs and SAT")
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.jobs < 1:
        parser.error("expected positive job count")
    if args.json and (args.json.suffix != ".json" or args.json.resolve() == binary):
        parser.error("select a separate .json file")
    result = run(binary, args.jobs, args.quick)
    if args.json:
        args.json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    cases = result["cases"].values()
    count = sum(c["samples"] for c in cases if not c["first_difference"])
    print(len(cases), "cases including three faults,", count, "positive samples")
    if not args.quick:
        print(2*len(FORMATS)*len(cases), "hardware replays and as many SAT checks")


if __name__ == "__main__":
    main()
