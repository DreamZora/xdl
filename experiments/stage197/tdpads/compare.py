"""Only this step mounts both production and held-out TD results."""
from argparse import ArgumentParser
import os
from pathlib import Path

from ...evidence_output import save_report
from ..td.reports import require
from ..tdcarry.native import REVISION
from ..tdclock.mesh import inspector
from ..tdpins.compare import run

HERE = Path(__file__).resolve().parent


def main():
    cli = ArgumentParser(description=__doc__)
    for field in ("out", "stable", "training", "production", "prior", "joint"):
        cli.add_argument("--"+field, required=True, type=Path)
    args = cli.parse_args()
    for root in (args.prior, args.production):
        require((root/"revision.txt").read_text().strip() == REVISION, "matching production")
    os.umask(0o077)
    out = args.out.resolve()
    out.mkdir()
    command = inspector()
    for path, target in ((HERE/"verify.py", "/verify.py"), (HERE/"selection.py", "/selection.py"),
                         (HERE/"pads.py", "/pads.py"), (HERE.parent/"tdclock/fanout_check.py", "/fanout.py"),
                         (args.stable/"check.pnl", "/plan"), (args.stable/"design.bit", "/original.bit"),
                         (args.training/"model/fields.json", "/fields.json"),
                         (args.prior/"divider/base/delivery", "/prior"),
                         (args.production, "/production"), (args.joint, "/joint")):
        command.extend(["--ro-bind", path.resolve(strict=True), target])
    proc = run([*command, "/usr/bin/python3", "-SB", "/verify.py"], out/"check.log")
    if proc.stdout:
        save_report(out/"report.json", proc.stdout)
    require(proc.returncode == 0, "comparison")


if __name__ == "__main__":
    main()
