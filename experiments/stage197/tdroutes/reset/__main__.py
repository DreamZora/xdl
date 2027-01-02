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

HERE = Path(__file__).resolve().parent


def inspect(args):
    args.extended = args.archive/"tdcarry/routing-verify-1"
    args.passes = True
    command = mounts(args)
    mount(command, HERE/"sr.py", "sr.py")
    mount(command, args.archive/"tdcarry/join-1/model/expanded", "part")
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
    cli.add_argument("action", choices=("inspect",))
    args = cli.parse_args()
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    inspect(args)


if __name__ == "__main__":
    main()
