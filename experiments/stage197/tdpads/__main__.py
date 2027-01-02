"""Collect single-property probes separately from output register comparisons."""
from argparse import ArgumentParser
import os
from pathlib import Path

from ...evidence_output import save_report
from ..td.reports import require
from ..tdclock.mesh import inspector
from ..tdpins.compare import run


HERE = Path(__file__).resolve().parent


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("request", "train", "combinations"))
    cli.add_argument("--out", required=True, type=Path)
    cli.add_argument("--stable", required=True, type=Path)
    cli.add_argument("--adc", type=Path)
    cli.add_argument("--single", type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    out = args.out.resolve()
    out.mkdir()
    cmd = [*inspector(), "--ro-bind", HERE/"pads.py", "/pads.py",
           "--ro-bind", (args.stable/"check.pnl").resolve(strict=True), "/plan"]
    if args.action in ("request", "combinations"):
        cmd.extend(["--ro-bind", HERE/"selection.py", "/selection.py"])
        (out/"samples").mkdir()
        cmd.extend(["--bind", out/"samples", "/samples", "--ro-bind", args.adc.resolve(strict=True), "/adc"])
    elif args.action == "train":
        (out/"model").mkdir()
        cmd.extend(["--bind", out/"model", "/model", "--ro-bind", args.single.resolve(strict=True), "/single",
                    "--ro-bind", (args.stable/"design.bit").resolve(strict=True), "/original.bit"])
    result = run([*cmd, "/usr/bin/python3", "-SB", "/pads.py", args.action], out/"check.log")
    require(result.returncode == 0, "failed "+args.action)
    save_report(out/"report.json", result.stdout)


if __name__ == "__main__":
    main()
