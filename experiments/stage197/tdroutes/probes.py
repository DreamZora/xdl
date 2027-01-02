"""Collect the additional selector controls without exposing TD to the generator."""
from argparse import ArgumentParser
from pathlib import Path
import os

from ...evidence_output import save_report
from .compare import calibration, inputs, run


def main():
    cli = ArgumentParser(description=__doc__)
    inputs(cli)
    cli.add_argument("--held", type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    out = args.out.resolve()
    out.mkdir()
    src = Path(__file__).resolve().parent.parent
    reader = calibration(args, src)
    reader.extend(["--ro-bind", src/"tdroutes/selection.py", "/selection.py",
                   "--ro-bind", src/"tdroutes/branches.py", "/branches.py",
                   "--ro-bind", args.held.resolve(), "/held"])
    area = out / "inputs"
    area.mkdir()
    action = run([*reader, "--bind", area, "/out", "/usr/bin/python3", "-SB", "/selection.py"],
                 out/"audit.log")
    if action.returncode:
        raise ValueError("private selector check failed")
    save_report(out/"report.json", action.stdout)


if __name__ == "__main__":
    main()
