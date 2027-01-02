"""Check the remaining three edge selectors separately from the upstream endpoints."""
from argparse import ArgumentParser
import os
import json
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tdpins.compare import run
from ...tddata import boards
from ..divider.__main__ import mounts
from .__main__ import HERE, TRAIN, TEST

ARCHIVES = (("pilot-eede0e55", boards.PILOT), ("others-eede0e55", boards.OTHERS),
            ("reserve-7c96323e", boards.RESERVE), ("fresh-8c07a164", boards.FRESH), *TRAIN, *TEST)


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("archive", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    commands = cli.add_subparsers(required=True, dest="action")
    for action in ("scan", "inputs", "south", "tail", "verify"):
        cmd = commands.add_parser(action)
        if action == "verify":
            for option in ("scan", "first", "second", "third"):
                cmd.add_argument("--"+option, type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    args.out.mkdir()
    dest = args.out/"private"
    dest.mkdir()
    a = args.archive
    p = a/"tdcarry"
    args.extended = p/"routing-verify-1"
    args.passes = True
    command = mounts(args)

    def mount(src, dst):
        command.extend(["--ro-bind", src.resolve(strict=True), "/"+dst])

    for module in ("edge", "longline"):
        mount(HERE/(module+".py"), module+".py")
    mount(a/"tddata/fresh-8c07a164/hand_blink/area-3/td/design.pnl", "hand.pnl")
    if args.action in ("scan", "verify"):
        mount(p/"edge-codes-1/private/detail.json", "codes.json")
        mount(p/"edge-check-1/private/detail.json", "review.json")
        mount(p/"source-offsite-5/cases.json", "archive.json")
        archive = [case for _, cases in ARCHIVES for case in cases if case != "yadan_blink/default-1"]
        save_report(args.out/"labels.json", json.dumps(archive)+"\n")
        mount(args.out/"labels.json", "labels.json")
        mount(a/"tdclock/5db6a3ee/training.json", "controls.json")
        mount(a/"tdclock/217761e7/constants.json", "constants.json")
        for source, cases in ARCHIVES:
            for case in cases:
                if case not in ("yadan_blink/default-1", "yadan_blink/area-1"):
                    mount(args.original/source/case/"td/design.pnl", "history/"+case)
                    index = str(archive.index(case))
                    mount(p/"source-offsite-5/samples"/index, "samples/"+index)
        mount(a/"tddata/fresh-8c07a164/hand_blink/area-3/td/design.bit", "hand.bit")
    else:
        mount(a/"td/20270101-066b90fb/hand_blink/area-1/inputs/top.adc", "hand.adc")
    if args.action == "verify":
        mount(args.scan/"private/sweep.json", "sweep.json")
        for batch, labels in [(args.first, ("mid6", "mid2", "east6", "east2", "restore")),
                              (args.second, ("south2", "south6")), (args.third, ("tail2", "tail6"))]:
            for label in labels:
                for file in ("td.log", "sample.json", "td/check.pnl", "td/design.bit"):
                    mount(batch/label/file, "vendor/"+label+"/"+file)
    result = run([*command, "--bind", dest, "/out", "/usr/bin/python3", "-SB", "/longline.py", args.action],
                 args.out/"worker.log")
    save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, args.action)


if __name__ == "__main__":
    main()
