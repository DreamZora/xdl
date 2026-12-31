"""Check local -> AHB-Lite handshakes, fault signatures and all four outputs."""
from argparse import ArgumentParser
import json
from pathlib import Path
from types import SimpleNamespace

from ...baselines.runner import execute, interface
from ...stage7d.measure import digest, version
from . import GRAPH, INPUTS, OUTPUTS, SOURCES, coverage, suite


# First difference, indexed from the initial reset sample. Preserve signal order.
FAULTS = {
    "round_address": ("launch ? addr : address", "launch ? addr & 4294967292 : address",
                      (2, "after", "haddr", 0x80000403, 0x80000400)),
    "force_word": ("sending ? width +& 0 : 0", "sending ? 2 : 0", (2, "after", "hsize", 0, 2)),
    "ignore_grant": ("(sending & hready) ? DATA", "sending ? DATA",
                     (3, "after", "htrans", 2, 0)),
    "write_next": ("(active & writing) ? payload", "(active & writing) ? req_data",
                   (5, "after", "hwdata", 0x44000000, 0)),
    "ignore_wait": ("active & hready", "active", (6, "before", "rsp_valid", 0, 1)),
    "consume_on_stall": ("done ? (rsp_ready ? IDLE : HOLD)", "done ? IDLE",
                         (8, "after", "req_ready", 0, 1)),
    "fetch_as_data": ("(sending & opcode) ? 2 : 3", "3", (10, "after", "hprot", 2, 3)),
    "unbuffered": ("held ? payload : done", "held ? (writing ? 0 : hrdata) : done",
                   (16, "before", "rsp_data", 0xA0000202, 0xA0000203)),
    "error_early": ("active & hready", "active & (hready | hresp)",
                    (22, "before", "rsp_valid", 0, 1)),
    "ignore_error": ("(done & hresp)", "(done & 0)", (23, "before", "rsp_error", 1, 0)),
    "lose_error": ("save ? hresp : fault", "save ? 0 : fault", (23, "after", "rsp_error", 1, 0)),
    "leak_read": ("(!writing & !hresp)", "!writing",
                  (29, "before", "rsp_data", 0, 0xA0000403)),
    "consume_rx": ("(index == 1025) | (index == 1054)", "(index == 1054)",
                   (30, "after", "rsp_valid", 1, 0)),
    "consume_claim": ("(index == 1025) | (index == 1054)", "(index == 1025)",
                      (33, "after", "rsp_valid", 1, 0)),
}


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
    spec = SimpleNamespace(SOURCES=SOURCES, GRAPH=GRAPH, INPUTS=INPUTS, OUTPUTS=OUTPUTS,
                           FAULTS={name: ("AhbBridge.xdl", *fault) for name, fault in FAULTS.items()})
    rows = suite()
    case = interface(spec, rows)
    counts = coverage(rows)
    hashes = {k: digest(v) for k, v in engines.items()}
    result = execute(spec, case, engines, args.quick)
    result.update(samples=len(rows), counts=counts, tools=tools, engines=hashes, faults={})
    print(f"AhbBridge {len(rows)} samples, {counts['completed']} AHB transfers", flush=True)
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
