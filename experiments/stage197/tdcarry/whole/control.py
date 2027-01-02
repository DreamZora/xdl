"""Read the previous TD register calibration and compare with an existing merged package."""
from argparse import ArgumentParser
import os
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tdpins.compare import run
from ..joint import mount, CASES
from ..replay import calibration


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("archive", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("--combined", type=int, required=True)
    cli.add_argument("--prepare", action="store_true", help="prepare only the local site fields")
    args = cli.parse_args()
    args.archive = args.archive.resolve(strict=True)
    carry = args.archive/"tdcarry"
    args.out = args.out.resolve()
    require(args.out.parent == carry and args.out.name.startswith("whole-"), "private output")
    require(os.sched_getaffinity(0) == {3}, "taskset -c 3")
    os.umask(0o077)
    args.out.mkdir()
    args.original = args.archive/"tddata"
    args.hand = args.original/"others-eede0e55/hand_blink/default-1/td"
    args.fields = args.archive/"tdhalves/d057b06b/fields.json"
    cmd = calibration(args)
    here = Path(__file__).resolve().parent
    merged = carry/f"connected-{args.combined}"
    mount(cmd, here/"check.py", "prior.py")
    for name in ("scope.py", "enables.py"):
        mount(cmd, here/name, name)
    mount(cmd, args.archive/"tdclock/5db6a3ee/training.json", "controls.json")
    mount(cmd, args.archive/"tdclock/217761e7/constants.json", "constants.json")
    mount(cmd, merged/"revision.txt", "revision.txt")
    mount(cmd, merged/"data/device.toml", "combined.toml")
    if args.prepare:
        proc = run([*cmd, "--bind", args.out, "/new", "/usr/bin/python3", "-SB", "/enables.py",
                    "prepare"], args.out/"private.log")
        save_report(args.out/"report.json", proc.stdout)
        require(proc.returncode == 0, "enable preparation")
        return
    for case in CASES:
        for file in ("check.pnl", "design.bit"):
            mount(cmd, carry/"join-td-1"/case/"td"/file, case+"/"+file)
        for file in ("report.json", "layout.json", "image.bit", "circuit.json"):
            mount(cmd, merged/case/"delivery"/file, case+"/"+file)
    for name in ("pullup", "none", "pulldown", "keeper", "restore"):
        mount(cmd, carry/"transport-cmd-pads-1"/name/"td/design.bit", "unused/"+name+".bit")
    proc = run([*cmd, "/usr/bin/python3", "-SB", "/enables.py", "audit"], args.out/"private.log")
    save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, "control audit")


if __name__ == "__main__":
    main()
