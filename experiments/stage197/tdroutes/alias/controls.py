"""Isolate three independent hand-written controls from the target divider."""
from argparse import ArgumentParser
import os
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tdclock.mesh import inspector
from ...tdpins.compare import run
from ..divider.__main__ import mounts

HERE = Path(__file__).resolve().parent
CONTROLS = {"plans":("others-eede0e55", "default-7"), "fit":("boundary-730dd1cb", "default-16"),
            "review":("ownership-99b982b4", "timing-20")}


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--vendor", type=Path)
    cli.add_argument("--survey", type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    args.archive = args.archive.resolve(strict=True)
    if args.vendor is None:
        cmd = inspector()
        (args.out/"inputs").mkdir()
        cmd.extend(["--bind", args.out/"inputs", "/out"])
    else:
        args.passes = True
        args.action = main
        args.extended = args.archive/"tdcarry/routing-verify-1"
        cmd = mounts(args)
        cmd.extend(["--ro-bind", args.vendor.resolve(strict=True), "/vendor",
                    "--ro-bind", HERE/"alias.py", "/alias.py"])
    if args.survey:
        require(args.vendor is not None, "TD controls required")
        cmd.extend(["--ro-bind", (args.survey/"all.json").resolve(strict=True), "/all.json",
                    "--ro-bind", HERE/"witness.py", "/witness.py", "--bind", args.out, "/resolved"])
    for name,(folder, key) in CONTROLS.items():
        origin = args.archive/"tddata"/folder/"hand_blink"/key/"td"
        cmd.extend(["--ro-bind", origin/"design.pnl", "/"+name+".pnl"])
        if args.vendor is None:
            source = args.archive/"td/20270101-066b90fb/hand_blink"/(key if name == "plans" else
                    key.split("-")[0]+"-1")/"inputs/top.adc"
            cmd.extend(["--ro-bind", source, "/"+name+".adc"])
        else:
            cmd.extend(["--ro-bind", origin/"design.bit", "/"+name+".bit"])
    cmd.extend(["--ro-bind", HERE/"turn.py", "/reflect.py", "/usr/bin/python3", "-SB", "/reflect.py",
                "read" if args.vendor else "inputs"])
    result = run(cmd, args.out/"check.log")
    save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, "turn controls")


if __name__ == "__main__":
    main()
