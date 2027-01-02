"""Run the physically isolated pad route experiments."""
from argparse import ArgumentParser
from pathlib import Path
import os

from ...evidence_output import save_report
from ..td.reports import require
from ..tdclock.mesh import inspector
from ..tdpins.compare import run

HERE = Path(__file__).resolve().parent
SAMPLES = {"d": "others-eede0e55/hand_blink/default-7", "ce":"others-eede0e55/hand_blink/default-41",
           "rst":"reserve-7c96323e/hand_blink/timing-41"}


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("controls",))
    for field in ("out","archive"):
        cli.add_argument("--"+field,type=Path,required=True)
    args = cli.parse_args()
    os.umask(0o077)
    out = args.out.resolve()
    out.mkdir()
    archive = args.archive.resolve(strict=True)
    command = inspector()
    for key, path in SAMPLES.items():
        command.extend(["--ro-bind", archive/"tddata"/path/"td/design.pnl", "/"+key+".pnl"])
    command.extend(["--ro-bind", archive/"td/20270101-066b90fb/hand_blink/default-7/inputs/top.adc", "/adc",
                    "--ro-bind", HERE/"branches.py", "/branches.py"])
    (out/"samples").mkdir()
    proc = run([*command,"--bind",out/"samples","/out","/usr/bin/python3","-SB","/branches.py",args.action],
               out/"check.log")
    if proc.stdout:
        save_report(out/"report.json",proc.stdout)
    require(proc.returncode == 0, args.action)


if __name__ == "__main__":
    main()
