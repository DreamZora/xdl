"""R6b.2 measured local-port replay, with a paired IrqCore32 control."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from types import SimpleNamespace

from ...baselines.runner import execute, interface
from ...interrupts.local import GRAPH as LEGACY
from ...round2.enable.check import hardware
from ...stage7d.measure import digest, version
from .. import baseline
from . import GRAPH, INPUTS, OUTPUTS, SOURCES
from .check import prepare
from .faults import FAULTS


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--quick", action="store_true", help="skip hardware and source maps")
    parser.add_argument("--jobs", type=int, default=1, help="concurrent fault runs")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    engines = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        engines["orc"] = args.orc.resolve(strict=True)
    if args.json and args.json.resolve() in engines.values():
        parser.error("choose a separate report path")
    if args.jobs < 1:
        parser.error("expected a positive job count")
    tools = [version(args.compiler, "--version")]
    if not args.quick:
        tools.extend((version("yosys", "-V"), version("iverilog", "-V"), version("vvp", "-V")))
    hashes = {k: digest(v) for k, v in engines.items()}
    rows, scenarios = prepare()
    paired = baseline.old_rows()
    observations = baseline.audit(paired)
    result = dict(scenarios=scenarios, tools=tools, engines=hashes, faults={})

    def run(spec, case):
        record = execute(spec, case, engines, quick=True)
        if not args.quick:
            record.update(hardware(spec, case, engines["interpreter"]))
        record["samples"] = len(case.vectors)
        print(case.name, record["samples"], "samples", flush=True)
        return record

    spec = SimpleNamespace(SOURCES=SOURCES, GRAPH=GRAPH, INPUTS=INPUTS, OUTPUTS=OUTPUTS, FAULTS=FAULTS)
    case = interface(spec, rows)
    result["pipe"] = run(spec, case)
    old = SimpleNamespace(SOURCES=["examples/rv32/IrqCore32.xum", *SOURCES[1:]],
                          GRAPH=LEGACY, INPUTS=INPUTS, OUTPUTS=OUTPUTS)
    result["legacy"] = run(old, interface(old, paired))
    result["legacy"].update(retired=len(observations["commits"]), effects=observations["effects"])

    def fault(name):
        return execute(spec, case, engines, args.quick, name)

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for name, stats in zip(FAULTS, pool.map(fault, FAULTS), strict=True):
            result["faults"][name] = stats
            print(name, *stats["first_difference"], flush=True)
    if hashes != {k: digest(v) for k, v in engines.items()}:
        raise ValueError("compiler changed during replay")
    if args.json:
        args.json.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
