"""Validate edge routing only in the authorized offline TD workspace."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tdpins.compare import run
from ...tddata import boards
from ..divider.__main__ import mounts

HERE = Path(__file__).resolve().parent
TRAIN = (("serial-78ce7a43", boards.SERIAL), ("switches-b1f8e2f2", boards.SWITCHES),
         ("selectors-7aa78a44", boards.SELECTORS), ("boundary-730dd1cb", boards.BOUNDARY))
TEST = (("routing-c12d9068", boards.ROUTING), ("ownership-99b982b4", boards.OWNERSHIP),
        ("special-28e455b1", boards.SPECIAL))


def main():
    cli = ArgumentParser(description=__doc__)
    for option in ("out", "archive"):
        cli.add_argument("--"+option, type=Path, required=True)
    cli.add_argument("action", choices=("survey", "learn", "codes", "check"))
    cli.add_argument("--codes", type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    args.extended = args.archive/"tdcarry/routing-verify-1"
    args.passes = True
    command = mounts(args)
    command.extend(["--ro-bind", HERE/"probe.py", "/probe.py"])
    command.extend(["--ro-bind", HERE.parent/"columns.py", "/columns.py"])
    for tag, batch in (("extra", TRAIN), ("challenge", TEST)):
        if args.action in ("learn","codes") and tag == "challenge" or args.action == "check" and tag == "extra":
            continue
        for folder, cases in batch:
            for case in cases:
                top = args.original/folder/case/"td"
                command.extend(["--ro-bind", top/"design.pnl", "/"+tag+"/"+case])
                if args.action != "survey":
                    command.extend(["--ro-bind", top/"design.bit", "/images/"+case])
    if args.action == "check":
        command.extend(["--ro-bind", (args.codes/"private/fields.json").resolve(strict=True), "/candidates.json"])
    private = args.out/"private"
    private.mkdir()
    command.extend(["--bind", private, "/out"])
    result = run([*command, "/usr/bin/python3", "-SB", "/probe.py", args.action], args.out/"diagnostics.log")
    save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, args.action)


if __name__ == "__main__":
    main()
