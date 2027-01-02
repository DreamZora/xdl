"""User PNL input selector controls, generated and read in separate offline namespaces."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ...evidence_output import save_report
from ..td.reports import require
from ..tdclock.mesh import inspector
from ..tdpins.compare import run
from .native import HERE
from .replay import calibration


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    commands = parser.add_subparsers(required=True, dest="action")
    paths = ["original", "fields", "hand", "training", "test"]
    for action, args in (("inputs", ["first", "remote"]), ("model", [*paths, "part"]),
                         ("read", [*paths, "production", "moves", "edits", "first_delivery"])):
        sub = commands.add_parser(action)
        for name in args:
            sub.add_argument("--"+name.replace("_", "-"), required=True, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    if args.action == "inputs":
        command = inspector()
        for tag, tile, root in (("training", "x1y56", args.first), ("test", "x38y4", args.remote)):
            folder = args.out/tag
            folder.mkdir()
            command.extend(["--bind", folder, "/inputs/"+tag])
            for z in range(4):
                origin = (root/f"{tile}z{z}"/"0").resolve(strict=True)
                for src, target in (("td/design.pnl", "base.pnl"), ("truth.adc", "base.adc")):
                    command.extend(["--ro-bind", origin/src, f"/{tag}/{z}/{target}"])
    else:
        command = calibration(args)
        for name in ("training", "test"):
            command.extend(["--ro-bind", getattr(args, name).resolve(strict=True), "/selectors/"+name])
        if args.action == "model":
            (args.out/"model").mkdir()
            command.extend(["--bind", args.out/"model", "/model", "--ro-bind", args.part.resolve(), "/part",
                            "--ro-bind", HERE/"model.py", "/source.py"])
        else:
            for name in ("production", "moves", "edits", "first_delivery"):
                command.extend(["--ro-bind", getattr(args, name).resolve(strict=True), "/selectors/"+name])
            command.extend(["--ro-bind", HERE.parent/"tdclock/fanout_check.py", "/fanout.py",
                            "--ro-bind", HERE/"audit.py", "/audit.py"])
    proc = run([*command, "--ro-bind", HERE/"source_check.py", "/select_input.py",
                "/usr/bin/python3", "-SB", "/select_input.py", args.action], args.out/"diagnostics.log")
    if proc.stdout:
        save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, args.action)


if __name__ == "__main__":
    main()
