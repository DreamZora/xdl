"""Capture permitted serial controls through TD's normal, offline batch interface."""
from argparse import ArgumentParser
import os
from pathlib import Path

from .....evidence_output import save_report
from ....td.reports import require
from ....tdcarry.joint import mount
from ....tdcarry.transport.options import GROUPS, run
from ....tdclock.mesh import inspector
from ....tdpins.compare import run as inspect
from .sequences import cuts

SOURCE = {
    "hand": ("tdroutes/clk-full-id-2/hand_blink", "td/20270101-066b90fb/hand_blink/default-1/inputs/top.adc"),
    "serial": ("tdroutes/clk-full-id-2/yadan_monitor", "td/20270101-066b90fb/yadan_monitor/default-1/inputs/top.adc"),
    "other": ("tdpads/serial-review-1/base/base", "tdpads/serial-review-in-1/data/base/base.adc"),
}


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("label", choices=SOURCE)
    for key in ("td-root", "license-dir", "archive", "out"):
        cli.add_argument("--"+key, type=Path, required=True)
    args = cli.parse_args()
    require(os.sched_getaffinity(0) == {3}, "CPU 3")
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    require(args.out.parent == args.archive/"tdcarry" and args.out.name.startswith("serial-periphery-"), "private path")
    original, adc = SOURCE[args.label]
    os.umask(0o077)
    args.out.mkdir()
    args.inputs = args.out/"inputs"
    args.inputs.mkdir()
    cmd = inspector()
    save_report(args.out/"label", args.label)
    mount(cmd, args.out/"label", "label")
    mount(cmd, args.archive/original/"td/check.pnl", "original.pnl")
    mount(cmd, args.archive/adc, "original.adc")
    mount(cmd, Path(__file__).with_name("sequences.py"), "sequences.py")
    proc = inspect([*cmd, "--bind", args.inputs, "/out", "/usr/bin/python3", "-SB", "/sequences.py"],
                   args.out/"prepare.log")
    require(proc.returncode == 0, "input preparation")
    args.group = "pads"
    for name, _ in cuts(args.label):
        args.design = name
        command = GROUPS["pads"].get(name, "") if args.label == "other" else ""
        require(run(args, name, command) == 0, "failed TD request "+name)


if __name__ == "__main__":
    main()
