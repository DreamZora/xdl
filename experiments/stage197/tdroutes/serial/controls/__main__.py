"""Offline serial-control calibration. Do not mount the target image to predict links."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from .....evidence_output import save_report
from ....td.reports import require
from ....tdcarry.joint import mount
from ....tddata.boards import PILOT, OTHERS, RESERVE, FRESH
from ....tdpins.compare import run
from ...alias.__main__ import GROUPS
from ...divider.__main__ import mounts, learn
from ..__main__ import TARGET

HERE = Path(__file__).resolve().parent
START = [("pilot-eede0e55", PILOT), ("others-eede0e55", OTHERS),
         ("reserve-7c96323e", RESERVE), ("fresh-8c07a164", FRESH)]


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--inventory", type=Path, required=True)
    cli.add_argument("--prepare", action="store_true")
    cli.add_argument("--requests", type=Path)
    cli.add_argument("--vendor", type=Path)
    cli.add_argument("--history", type=Path)
    args = cli.parse_args()
    if not args.prepare and not (args.requests and args.vendor and args.history):
        cli.error("prediction requires --requests, --vendor and --history")
    os.umask(0o077)
    args.out = args.out.resolve()
    args.out.mkdir()
    args.archive = args.archive.resolve(strict=True)
    args.action = learn
    cmd = mounts(args)
    samples = []
    for i, (folder, cases) in enumerate(START+GROUPS):
        for case in cases:
            if case == TARGET:
                continue
            td = args.original/folder/case/"td"
            mount(cmd, td/"design.pnl", "plans/"+case)
            samples.append((case, "study" if i < 4 else "fit" if i < 8 else "review"))
    require(len(samples) == 233, "training size")
    routes = HERE.parents[1]
    mount(cmd, routes/"divider/inspect_routes.py","inspect_routes.py")
    mount(cmd, HERE/"trials.py", "trials.py")
    mount(cmd, routes/"divider/detours.py","detours.py")
    if args.prepare:
        mount(cmd, args.archive/"td/20270101-066b90fb/yadan_monitor/default-1/inputs/top.adc","pins")
    else:
        mount(cmd, args.history/"cases.json", "cases.json")
        for i in range(len(samples)):
            mount(cmd, args.history/"data"/f"{i}.bin", "images/"+str(i))
        mount(cmd, args.archive/"tdclock/5db6a3ee/training.json","controls.json")
        mount(cmd, args.archive/"tdclock/217761e7/constants.json","constants.json")
        mount(cmd, HERE/"fit.py","fit.py")
        save_report(args.out/"samples.json", json.dumps(samples)+"\n")
        mount(cmd, args.out/"samples.json", "samples.json")
        mount(cmd, args.archive/"tdcarry/serial-review-1/data/extended.json", "extended.json")
        mount(cmd, args.inventory/"data/ledger.json", "ledger.json")
        mount(cmd, HERE/"project.py", "project.py")
        mount(cmd, routes/"divider/measure.py", "measure.py")
        mount(cmd, routes.parent/"tdclock/system_check.py", "system_check.py")
        mount(cmd, args.requests/"data", "requested")
        mount(cmd, args.vendor, "vendor")
    (args.out/"data").mkdir()
    script = "/trials.py" if args.prepare else "/project.py"
    result = run([*cmd, "--bind", args.out/"data", "/out", "/usr/bin/python3", "-SB", script],
                 args.out/"worker.log")
    save_report(args.out/"report.json", result.stdout)
    require(result.returncode == 0, "serial controls")


if __name__ == "__main__":
    main()
