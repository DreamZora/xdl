"""Validate the stand-alone control wrapper on the shared baseline paths."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...baselines.runner import execute, interface
from ...stage7d.measure import digest, version
from .priority import render
from .reference import INPUTS, OUTPUTS, suite

DUT = Path(__file__).with_name("Launch.xum")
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
    cli.add_argument("--ordered", action="store_true", help="test the priority list lowering")
    args = cli.parse_args()
    source = DUT.read_text()
    if render(source) != source:
        raise ValueError("library expansion changed the explicit baseline")
    faults = FAULTS.copy()
    if args.ordered:
        faults["lost_completion"] = (DUT.name, "succeeded ? 1 : (dismiss ? 0 : success)",
                                     "dismiss ? 0 : (succeeded ? 1 : success)",
                                     FAULTS["lost_completion"][-1])
    with TemporaryDirectory(prefix="control-") as directory:
        project = Path(directory) / DUT.name
        project.write_text(render(source, args.ordered))
        _, original, replacement, _ = faults["lost_completion"]
        if project.read_text().replace(original, replacement) != render(source, args.ordered, True):
            raise ValueError("priority reversal disagrees with the tested mutation")
        check(args, project, faults)


def check(args, project, faults):
    engines = {"interpreter": args.compiler.resolve(strict=True)}
    if args.orc:
        engines["orc"] = args.orc.resolve(strict=True)
    spec = SimpleNamespace(SOURCES=(project,), INPUTS=INPUTS, OUTPUTS=OUTPUTS,
                           GRAPH={DUT.stem: {}}, FAULTS=faults)
    rows, details = suite()
    case = interface(spec, rows)
    tools = [version(engines["interpreter"], "--version")]
    if not args.quick:
        tools += [version("iverilog", "-V"), version("yosys", "-V")]
    report = dict(engines={k: digest(v) for k, v in engines.items()}, tools=tools,
                  samples=len(rows), details=details, paths=len(engines) + (0 if args.quick else 8),
                  design=execute(spec, case, engines, args.quick),
                  faults={f: execute(spec, case, engines, args.quick, f) for f in faults})
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
