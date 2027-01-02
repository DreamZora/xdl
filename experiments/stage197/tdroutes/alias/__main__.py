"""Read only approved local TD observations. No target image during selection."""
from argparse import ArgumentParser
import os
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tddata.boards import SERIAL, SWITCHES, SELECTORS, BOUNDARY, ROUTING, OWNERSHIP, SPECIAL
from ...tdpins.compare import run
from ..divider.__main__ import mounts

HERE = Path(__file__).resolve().parent
GROUPS = [("serial-78ce7a43", SERIAL), ("switches-b1f8e2f2", SWITCHES),
          ("selectors-7aa78a44", SELECTORS), ("boundary-730dd1cb", BOUNDARY),
          ("routing-c12d9068", ROUTING), ("ownership-99b982b4", OWNERSHIP),
          ("special-28e455b1", SPECIAL)]


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("action", choices=("survey","prepare","boundary","mixed"))
    args = cli.parse_args()
    os.umask(0o077)
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    args.out.mkdir()
    args.extended = args.archive/"tdcarry/routing-verify-1"
    args.passes = True
    command = mounts(args)
    for i, (folder, cases) in enumerate(GROUPS):
        for name in cases:
            src = args.original/folder/name/"td/design.pnl"
            dst = "fit" if i < 4 else "review"
            command.extend(["--ro-bind", src.resolve(strict=True), "/"+dst+"/"+name])
    script = {"survey":"alias", "prepare":"resolve", "mixed":"resolve", "boundary":"boundary"}[args.action]
    for name in ("alias", "resolve", "witness", "boundary"):
        command += ["--ro-bind", HERE/(name+".py"), "/"+name+".py"]
    (args.out/"data").mkdir()
    command += ["--bind", args.out, "/private", "--bind", args.out/"data", "/out",
                "/usr/bin/python3", "-SB", "/"+script+".py", args.action]
    result = run(command, args.out/"survey.log")
    save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, "alias survey")


if __name__ == "__main__":
    main()
