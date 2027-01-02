"""Offline reset routing and bit comparison against licensed TD user data."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tdpins.compare import run
from ...tdcarry.joint import CASES, mount
from ...tdroutes.divider.__main__ import mounts
from ...tddata.boards import BOUNDARY, FRESH, OTHERS, OWNERSHIP, RESERVE, ROUTING, SPECIAL, SWITCHES

HERE = Path(__file__).resolve().parent


def inspect(args):
    args.extended = args.archive/"tdcarry/routing-verify-1"
    args.passes = True
    command = mounts(args)
    mount(command, HERE/"sr.py", "sr.py")
    mount(command, args.archive/"tdcarry/join-1/model/expanded", "part")
    mount(command, args.archive/"tdroutes/special-cal-28e455b1/model/alignment.json", "alignment.json")
    if args.action in ("train", "verify"):
        mount(command, HERE/"corner.py", "corner.py")
        groups = (("others-eede0e55", OTHERS), ("reserve-7c96323e", RESERVE),
                  ("switches-b1f8e2f2", SWITCHES), ("fresh-8c07a164", FRESH),
                  ("boundary-730dd1cb", BOUNDARY), ("routing-c12d9068", ROUTING),
                  ("ownership-99b982b4", OWNERSHIP), ("special-28e455b1", SPECIAL))
        for i, (folder, cases) in enumerate(groups):
            for case in cases:
                design, label = case.split("/")
                if design == "yadan_monitor" or i < 3 and design == "hand_blink" and not label.endswith(("-41","-11")):
                    continue
                if i < 3 and design == "yadan_blink" and label.endswith("-1"):
                    continue
                if (design == "hand_blink" and i < 3) != (args.action == "train"):
                    continue
                sample = args.original/folder/case/"td"
                for ext in ("pnl", "bit"):
                    mount(command, sample/("design."+ext), f"observations/{case}.{ext}")
    if args.action == "verify":
        mount(command, args.candidate/"data/turn.json", "turn.json")
    directory = args.out/"data"
    directory.mkdir()
    proc = run([*command, "--bind", directory, "/out", "/usr/bin/python3", "-SB", "/sr.py", args.action],
               args.out/"worker.log")
    save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, args.action)


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("archive", "out"):
        cli.add_argument("--"+name, required=True, type=Path)
    cli.add_argument("action", choices=("inspect", "train", "verify"))
    cli.add_argument("--candidate", type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    inspect(args)


if __name__ == "__main__":
    main()
