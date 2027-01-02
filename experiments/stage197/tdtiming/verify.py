"""Independently read TD reports in a namespace without tools, board or installation."""
from argparse import ArgumentParser
import os
from pathlib import Path

from ...evidence_output import save_report
from ..td.reports import require
from ..tdclock.mesh import inspector
from ..tdpins.compare import run


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("sample", "archive", "pilot", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    args.out.mkdir(parents=True)
    here = Path(__file__).resolve().parent
    cmd = inspector()

    def mount(src, dst):
        cmd.extend(["--ro-bind", src.resolve(strict=True), "/"+dst])

    mount(here/"read.py", "read.py")
    mount(here/"paths.py", "paths.py")
    mount(here.parent/"td/reports.py", "reports.py")
    for folder, fields in (("archive", ("sample.json", "td/design.bit")),
                           ("pilot", ("sample.json", "td/design.bit", "td/design.pnl"))):
        for name in fields:
            mount(getattr(args, folder)/"yadan_blink/default-1"/name, folder+"/"+name)
    for name in ("sample.json", "td", "td.log"):
        mount(args.sample/name, "new/"+name)
    proc = run([*cmd, "/usr/bin/python3", "-SB", "/read.py"], args.out/"diagnostics.log")
    save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, "timing readback")


if __name__ == "__main__":
    main()
