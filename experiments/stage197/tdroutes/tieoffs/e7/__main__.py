"""Use disjoint sets of prior user layouts in a network-isolated namespace."""
from argparse import ArgumentParser
import json
import os
import subprocess
from pathlib import Path

from .....evidence_output import save_report
from ....td.reports import require
from ....tddata.boards import SERIAL, SWITCHES, SELECTORS, BOUNDARY, ROUTING, OWNERSHIP, SPECIAL
from ....td.__main__ import BOX
from ...divider.__main__ import learn, mounts


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("archive", "out"):
        parser.add_argument("--"+name, required=True, type=Path)
    parser.add_argument("--candidate", type=Path)
    args = parser.parse_args()
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    os.umask(0o077)
    args.out.mkdir()
    # Only the calibration view. In particular never mount the original
    # divider PNL, the target .bit file or the target device package.
    args.action = learn
    reader = mounts(args)
    for path, dest in (("tdclock/5db6a3ee/training.json", "controls.json"),
                       ("tdclock/217761e7/constants.json", "constants.json")):
        reader.extend(["--ro-bind", args.archive/path, "/"+dest])
    if args.candidate:
        reader.extend(["--ro-bind", (args.candidate/"data/candidate.json").resolve(strict=True),
                       "/candidate.json"])
        groups = [("routing-c12d9068", ROUTING), ("ownership-99b982b4", OWNERSHIP), ("special-28e455b1", SPECIAL)]
    else:
        groups = [("serial-78ce7a43", SERIAL), ("switches-b1f8e2f2", SWITCHES),
                  ("selectors-7aa78a44", SELECTORS), ("boundary-730dd1cb", BOUNDARY)]
    names = []
    for folder, cases in groups:
        for case in cases:
            sample = args.original/folder/case/"td"
            reader.extend(["--ro-bind", sample/"design.pnl", "/plans/"+case,
                           "--ro-bind", sample/"design.bit", "/images/"+case])
            names.append(case)
    save_report(args.out/"files.json", json.dumps(names)+"\n")
    (args.out/"data").mkdir()
    command = [*BOX, *reader, "--bind", args.out/"data", "/out",
                "--ro-bind", args.out/"files.json", "/files.json",
                "--ro-bind", Path(__file__).with_name("audit.py").resolve(), "/e7.py",
                "/usr/bin/python3", "-SB", "/e7.py"]
    # Multiple independent audits share CPU 3. Bound actual compute separately.
    task = subprocess.run(["prlimit", "--cpu=180", "--", *command], stdin=subprocess.DEVNULL,
                          env={"PATH":"/usr/bin:/bin"}, text=True, capture_output=True, timeout=1800)
    save_report(args.out/"audit.log", task.stderr)
    save_report(args.out/"report.json", task.stdout)
    require(task.returncode == 0, "E7 audit")


if __name__ == "__main__":
    main()
