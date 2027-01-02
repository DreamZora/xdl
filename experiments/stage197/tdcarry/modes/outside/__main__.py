"""Study differences with the ninth merged package, without producing configuration."""
from argparse import ArgumentParser
import os
import json
from pathlib import Path

from .....evidence_output import save_report
from ....td.reports import require
from ....tdclock.mesh import inspector
from ....tdpins.compare import run
from ....tdroutes.divider.__main__ import mounts
from ...joint import mount, CASES
from ..history.__main__ import entries

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[2]


def census(args):
    carry = args.archive/"tdcarry"
    args.action = main
    args.passes = True
    args.extended = carry/"routing-verify-1"
    cmd = mounts(args)
    whole = SRC/"tdcarry/whole"
    for name in ("scope", "classify"):
        mount(cmd, whole/(name+".py"), name+".py")
    mount(cmd, whole/"check.py", "prior.py")
    mount(cmd, SRC/"tdroutes/divider/read.py", "routes.py")
    mount(cmd, args.archive/"tdclock/5db6a3ee/training.json", "controls.json")
    mount(cmd, args.archive/"tdclock/217761e7/constants.json", "constants.json")
    mount(cmd, carry/"modes-cal-2/data/controls.json", "selectors.json")
    merged = carry/"connected-9"
    mount(cmd, merged/"data/device.toml", "combined.toml")
    mount(cmd, merged/"revision.txt", "revision.txt")
    for case in CASES:
        for file in ("check.pnl", "design.bit"):
            mount(cmd, carry/"join-td-1"/case/"td"/file, case+"/"+file)
        for file in ("report.json", "layout.json", "image.bit", "circuit.json"):
            mount(cmd, merged/case/"delivery"/file, case+"/"+file)
    history = {}
    for group in entries().values():
        history.update(group)
    save_report(args.out/"history.json", json.dumps(list(history))+"\n")
    mount(cmd, args.out/"history.json", "history.json")
    for case, folder in history.items():
        for ext in ("pnl", "bit"):
            mount(cmd, args.archive/"tddata"/folder/case/"td"/("design."+ext), "history/"+case+"."+ext)
    return cmd


def probes(args):
    cmd = inspector()
    for stem in ("x19y30-12", "x3y2-03"):
        for mask in (0,3):
            key = stem+"-"+str(mask)
            mount(cmd, args.archive/"tdroutes/clk-mux-td-2"/key/"td/check.pnl", "original/"+key+".pnl")
            mount(cmd, args.archive/"tdroutes/clk-more-inputs"/(key+".adc"), "original/"+key+".adc")
    return cmd


def main():
    cli = ArgumentParser(description=__doc__)
    for key in ("archive", "out"):
        cli.add_argument("--"+key, type=Path, required=True)
    cli.add_argument("action", choices=["census", "probes"])
    args = cli.parse_args()
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    require(args.out.parent == args.archive/"tdcarry" and args.out.name.startswith("modes-"), "private output")
    require(os.sched_getaffinity(0) == {3}, "taskset -c 3")
    os.umask(0o077)
    args.out.mkdir()
    module = args.action
    command = probes(args) if module == "probes" else census(args)
    mount(command, HERE/(module+".py"), "main.py")
    data = args.out/"data"
    data.mkdir()
    worker = run([*command, "--bind", data, "/out", "/usr/bin/python3", "-SB", "/main.py"],
                 args.out/"diagnostics.log")
    if worker.stdout:
        save_report(args.out/"report.json", worker.stdout)
    require(worker.returncode == 0, module)


if __name__ == "__main__":
    main()
