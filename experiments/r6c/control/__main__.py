"""R6c.2 DMA register replay, independent of CPU and data-bus traffic."""
from argparse import ArgumentParser
import json
from pathlib import Path
from types import SimpleNamespace

from ...baselines.runner import execute, interface
from ...stage7d.measure import digest, version
from . import GRAPH, INPUTS, OUTPUTS, SOURCES
from .vectors import suite
from .verify import FAULTS, hardware


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--quick", action="store_true", help="skip hardware and source maps")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    engines = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        engines["orc"] = args.orc.resolve(strict=True)
    if args.json and args.json.resolve() in engines.values():
        parser.error("choose a separate report path")
    tools = [version(args.compiler, "--version")]
    if not args.quick:
        tools.extend((version("yosys", "-V"), version("iverilog", "-V"), version("vvp", "-V")))
    hashes = {k: digest(v) for k, v in engines.items()}
    spec = SimpleNamespace(SOURCES=SOURCES, GRAPH=GRAPH, INPUTS=INPUTS, OUTPUTS=OUTPUTS, FAULTS=FAULTS)
    rows, counts = suite()
    case = interface(spec, rows)
    result = execute(spec, case, engines, quick=True)
    result.update(coverage=counts, tools=tools, engines=hashes, faults={})
    if not args.quick:
        result.update(hardware(spec, case, engines["interpreter"]))
    print(case.name, len(rows), "samples", counts["handshakes"], flush=True)
    for name in FAULTS:
        stats = execute(spec, case, engines, args.quick, name)
        result["faults"][name] = stats
        print(name, *stats["first_difference"], flush=True)
    if hashes != {k: digest(v) for k, v in engines.items()}:
        raise ValueError("compiler changed during replay")
    if args.json:
        args.json.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
