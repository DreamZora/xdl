"""Audit only non-clock route candidates in the ninth joined divider image."""
from argparse import ArgumentParser
import os
import json
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tdpins.compare import run
from ..divider.__main__ import mounts
from .__main__ import HERE
from .turns import ARCHIVES


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("archive", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("action", choices=("inventory","proposal"))
    cli.add_argument("--exits", type=Path)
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

    for module in ("longline", "ownership"):
        mount(HERE/(module+".py"), module+".py")
    mount(a/"tdclock/217761e7/constants.json", "constants.json")
    mount(p/"connected-9/revision.txt", "revision.txt")
    mount(p/"connected-9/data/device.toml", "combined.toml")
    if args.action == "proposal":
        mount(p/"source-offsite-5/cases.json", "archive.json")
        archive = [case for _, cases in ARCHIVES for case in cases if case != "yadan_blink/default-1"]
        save_report(args.out/"labels.json", json.dumps(archive)+"\n")
        mount(args.out/"labels.json", "labels.json")
        for source, cases in ARCHIVES:
            for case in cases:
                if case not in ("yadan_blink/default-1", "yadan_blink/area-1"):
                    mount(args.original/source/case/"td/design.pnl", "history/"+case)
                    index = str(archive.index(case))
                    mount(p/"source-offsite-5/samples"/index, "samples/"+index)
    if args.action == "inventory":
        require(args.exits is not None, "provide the offsite proposal")
        mount(args.exits/"private/exits.json", "exits.json")
        mount(p/"connected-11/revision.txt", "revised.txt")
        for case in ("base","zero","clock","both","one","single","restore"):
            for name in ("check.pnl", "design.bit"):
                mount(p/"join-td-1"/case/"td"/name, case+"/"+name)
            mount(p/"connected-9"/case/"delivery/image.bit", case+"/image.bit")
            for name in ("report.json", "layout.json", "image.bit"):
                mount(p/"connected-11"/case/"delivery"/name, case+"/revised/"+name)
    result = run([*command, "--bind", dest, "/out", "/usr/bin/python3", "-SB", "/ownership.py", args.action],
                 args.out/"worker.log")
    save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, args.action)


if __name__ == "__main__":
    main()
