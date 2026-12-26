"""Validate the stand-alone control wrapper on the shared baseline paths."""
import argparse
import json
from pathlib import Path
from types import SimpleNamespace

from ...baselines.runner import execute, interface
from ...stage7d.measure import digest, version
from .reference import INPUTS, OUTPUTS, suite

DUT = Path(__file__).with_name("Launch.xdl")
FAULTS = {
    "busy_restart": (DUT.name, "start & !occupied", "start",
                     (4, "after", "launched", 0, 1)),
    "forward_new_config": (DUT.name, "begin_task ? shadow",
                           "begin_task ? (config_write ? config_data : shadow)",
                           (3, "after", "active", 0x3A, 0xB5)),
    "change_live_task": (DUT.name, "next snapshot = begin_task",
                         "next snapshot = config_write & occupied ? config_data : begin_task",
                         (5, "after", "active", 0x3A, 0xC1)),
    "early": (DUT.name, "let retired = outstanding & response", "let retired = issued",
              (7, "after", "busy", 1, 0)),
    "lost_completion": (DUT.name, "succeeded | (success & !dismiss)",
                        "(succeeded | success) & !dismiss", (9, "after", "done", 1, 0)),
    "ignore_error": (DUT.name, "retired & !response_error", "retired",
                     (13, "after", "done", 0, 1)),
}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", required=True, type=Path)
    cli.add_argument("--orc", type=Path)
    cli.add_argument("--quick", action="store_true")
    args = cli.parse_args()
    engines = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        engines["orc"] = args.orc.resolve(strict=True)
    spec = SimpleNamespace(SOURCES=(DUT,), INPUTS=INPUTS, OUTPUTS=OUTPUTS,
                           GRAPH={DUT.stem: {}}, FAULTS=FAULTS)
    rows, details = suite()
    case = interface(spec, rows)
    tools = [version(engines["interpreter"], "--version")]
    if not args.quick:
        tools += [version("iverilog", "-V"), version("yosys", "-V")]
    report = dict(engines={k: digest(v) for k, v in engines.items()}, tools=tools,
                  samples=len(rows), details=details, paths=len(engines) + (0 if args.quick else 8),
                  design=execute(spec, case, engines, args.quick),
                  faults={f: execute(spec, case, engines, args.quick, f) for f in FAULTS})
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
