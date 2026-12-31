"""First-difference probes for the fixed single-outstanding DMA workload."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...baselines import runner
from ...stage5.runner import edit
from ...stage6a.oracle import vectors_text
from ...stage7a.runner import invoke, success
from ...stage7d.measure import digest, version
from .. import single
from . import PLAN, DROPPED_RESET, FAULTS, calendar, where

REFERENCE = Path(single.__file__).with_name("results.json")
SPEC = SimpleNamespace(SOURCES=single.SOURCES, GRAPH=single.GRAPH, INPUTS=single.INPUTS,
                       OUTPUTS=single.OUTPUTS, FAULTS=FAULTS)


def missed_reset(engines, quick, rows):
    """Drive a missing reset on the last B. Keep the unmodified Xumi and expectations."""
    n = DROPPED_RESET[0]
    prefix = rows[:n]
    pins, after, before = prefix[-1]
    if not (pins["rst"] and pins["bvalid"] and before["bready"] and not after["done"]):
        raise ValueError(f"sample {n} is not a cancelled final B handshake")
    prefix[-1] = pins | {"rst": 0}, after, before
    case = runner.interface(single, prefix)
    text = vectors_text(case)
    result = dict(changed_input="rst", first_difference=DROPPED_RESET,
                  vectors_sha256=sha256(text.encode()).hexdigest())
    with TemporaryDirectory(prefix="xumi-dma-reset-") as tmp:
        work = Path(tmp)
        command = runner.project(work, engines["interpreter"], single)
        (work / "vectors.jsonl").write_text(text)
        for engine, binary in engines.items():
            args = [binary, *command[1:]]
            proc = invoke(work, args, "--sim", "vectors.jsonl", "--engine", engine, "--batch-size", "64")
            site = runner.check_fault(proc, args, case, DROPPED_RESET)
            if result.setdefault("diagnostic", site) != site:
                raise ValueError("inconsistent reset diagnosis")
        if not quick:
            result["hardware"] = {}
            for target in runner.FORMATS:
                source = success(invoke(work, command, "--emit", target))
                result["hardware"][target] = runner.hardware(work, single, case, target, source,
                                                             DROPPED_RESET, None)
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--quick", action="store_true", help="skip hardware and source maps")
    parser.add_argument("--jobs", type=int, default=1, help="independent temporary mutation builds")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    engines = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        engines["orc"] = args.orc.resolve(strict=True)
    files = [runner.ROOT / s for s in single.SOURCES]
    if args.json and args.json.resolve() in [*engines.values(), *files, REFERENCE]:
        parser.error("choose a separate report path")
    if args.jobs < 1:
        parser.error("jobs must be positive")
    tools = [version(args.compiler, "--version")]
    if not args.quick:
        tools.extend((version("yosys", "-V"), version("iverilog", "-V"), version("vvp", "-V")))
    hashes = {k: digest(v) for k, v in engines.items()}
    rows, ranges = calendar()
    clean = runner.execute(single, runner.interface(single, rows), engines, args.quick)
    reference = json.loads(REFERENCE.read_text())
    sources = {path.name: digest(path) for path in files}
    if (sources != reference["sources"] or len(rows) != reference["samples"] or
            clean["vectors_sha256"] != reference["vectors_sha256"]):
        raise ValueError("workload differs from single/results.json")
    if not args.quick:
        for target in runner.FORMATS:
            if clean["hardware"][target]["sha256"] != reference["hardware"][target]["sha256"]:
                raise ValueError(f"{target} differs from unmodified single engine")
        with TemporaryDirectory(prefix="xumi-dma-mapping-") as tmp:
            work = Path(tmp)
            command = runner.project(work, engines["interpreter"], single)
            mapping = json.loads(success(invoke(work, command, "--emit", "netmap")))
            if mapping["paths"] != {"DmaCopy": "DmaCopy", "DmaCopy.plan": "DmaPlan"}:
                raise ValueError("unexpected instance inventory")
            clean["plan_call"] = mapping["definitions"]["DmaCopy"]["instances"]["plan"]["source"]
    print("control", len(rows), "samples", flush=True)
    result = dict(engines=hashes, tools=tools, sources=sources, ranges=ranges, clean=clean, mutations={})

    def run(name):
        file, old, changed, fault = FAULTS[name]
        # A prefix ending at the predicted first mismatch still checks all
        # earlier cycles, including previous workloads and reset boundaries.
        case = runner.interface(SPEC, rows[:fault[0]])
        record = runner.execute(SPEC, case, engines, args.quick, name)
        path = next(p for p in files if p.name == file)
        record["instance"] = "DmaCopy.plan" if file == PLAN else "DmaCopy"
        record["mutated_sha256"] = sha256(edit(path.read_text(), old, changed).encode()).hexdigest()
        record.update(where(ranges, fault[0]))
        return record

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for name, record in zip(FAULTS, pool.map(run, FAULTS), strict=True):
            print(name, *record["first_difference"], flush=True)
            result["mutations"][name] = record
    reset = missed_reset(engines, args.quick, rows)
    reset.update(where(ranges, DROPPED_RESET[0]))
    result["missed_reset"] = reset
    print("missed_reset", *reset["first_difference"], flush=True)
    if hashes != {k: digest(v) for k, v in engines.items()} or sources != {p.name: digest(p) for p in files}:
        raise ValueError("compiler or project changed during replay")
    if args.json:
        args.json.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
