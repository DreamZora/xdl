"""Off-line union of the three new routing evidence sets for the original divider."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tdcarry.joint import CASES, mount
from ...tdpins.compare import run
from ..divider.__main__ import mounts


HERE = Path(__file__).resolve().parent


def worker(args):
    args.passes = True
    args.extended = args.archive/"tdcarry/routing-verify-1"
    cmd = mounts(args)
    mount(cmd, HERE.parent/"divider/read.py", "routes.py")
    mount(cmd, HERE/"combine.py", "combine.py")
    mount(cmd, args.archive/"tdcarry/join-1/model/expanded/device.toml", "prior.toml")
    (args.out/"data").mkdir()
    result = run([*cmd, "--bind", args.out/"data", "/out",
                  "/usr/bin/python3", "-SB", "/combine.py", args.action],
                 args.out/"worker.log")
    save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, args.action)


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    subs = cli.add_subparsers(required=True, dest="action")
    subs.add_parser("survey")
    args = cli.parse_args()
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    os.umask(0o077)
    args.out.mkdir()
    worker(args)


if __name__ == "__main__":
    main()
