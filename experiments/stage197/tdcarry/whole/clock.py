"""Check the real selection and occupancy behind the residual clock-related words."""
from argparse import ArgumentParser
import os
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tdpins.compare import run
from ...tdroutes.divider.__main__ import mounts
from ..joint import mount, CASES


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--combined", type=int, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    args.archive = args.archive.resolve(strict=True)
    carry = args.archive/"tdcarry"
    args.out = args.out.resolve()
    require(args.out.parent == carry and args.out.name.startswith("whole-"), "private output")
    require(os.sched_getaffinity(0) == {3}, "taskset -c 3")
    os.umask(0o077)
    args.out.mkdir()
    args.passes = True
    args.action = main
    args.extended = carry/"routing-verify-1"
    cmd = mounts(args)
    here = Path(__file__).resolve().parent
    merged = carry/f"connected-{args.combined}"
    mount(cmd, here/"check.py", "prior.py")
    for name in ("scope", "classify", "clocks"):
        mount(cmd, here/(name+".py"), name+".py")
    for name in ("access", "reader", "fixtures", "inferred"):
        mount(cmd, here.parents[1]/"tdclock"/(name+".py"), name+".py")
    mount(cmd, here.parents[1]/"tdroutes/divider/read.py", "routes.py")
    mount(cmd, args.archive/"tdclock/5db6a3ee/training.json", "controls.json")
    mount(cmd, args.archive/"tdclock/217761e7/constants.json", "constants.json")
    mount(cmd, merged/"revision.txt", "revision.txt")
    mount(cmd, merged/"data/device.toml", "combined.toml")
    for case in CASES:
        for file in ("check.pnl", "design.bit"):
            mount(cmd, carry/"join-td-1"/case/"td"/file, case+"/"+file)
        for file in ("report.json", "layout.json", "image.bit", "circuit.json"):
            mount(cmd, merged/case/"delivery"/file, case+"/"+file)
    proc = run([*cmd, "/usr/bin/python3", "-SB", "/clocks.py"], args.out/"private.log")
    save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, "clock audit")


if __name__ == "__main__":
    main()
