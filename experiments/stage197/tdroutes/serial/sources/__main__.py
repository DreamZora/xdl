"""Private offline route study. The target image is never an input."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from .....evidence_output import save_report
from ....td.reports import require
from ....tdcarry.joint import mount
from ....tdpins.compare import run
from ...divider.__main__ import mounts
from ...divider.probe import ARCHIVES
from ..__main__ import TARGET

HERE = Path(__file__).resolve().parent
ROUTES = HERE.parents[1]
CASES = {name:group for group, names in ARCHIVES for name in names if name != TARGET}


def base(args):
    args.extended = args.archive/"tdcarry/serial-review-1"
    args.passes = True
    reader = mounts(args)
    mount(reader, HERE/"census.py", "census.py")
    mount(reader, ROUTES/"divider/inspect_routes.py", "inspect_routes.py")
    return reader


def history(args):
    require(len(CASES) == 233, "sample names")
    cmd = base(args)
    save_report(args.out/"cases.json", json.dumps(list(CASES))+"\n")
    mount(cmd, args.out/"cases.json", "cases.json")
    for name, group in CASES.items():
        original = args.original/group/name/"td"
        mount(cmd, original/"design.pnl", "history/"+name)
        mount(cmd, original/"design.bit", "images/"+name)
    data = args.out/"data"
    for batch in range(0,len(CASES),50):
        result = run([*cmd, "--bind", data, "/out", "/usr/bin/python3", "-SB", "/census.py", str(batch)],
                     args.out/f"batch-{batch}.log")
        require(result.returncode == 0, "frame batch")
    result = run([*cmd, "--bind", data, "/out", "/usr/bin/python3", "-SB", "/census.py", "index"],
                 args.out/"census.log")
    save_report(args.out/"report.json",result.stdout)
    require(result.returncode == 0, "selector index")


def survey(args):
    cmd = base(args)
    mount(cmd, args.archive/"tdcarry/serial-inventory-1/data/ledger.json", "ledger.json")
    mount(cmd, args.history/"data/index.json", "index.json")
    mount(cmd, HERE/"options.py", "options.py")
    if args.mode in ("detours","pairs"):
        mount(cmd, ROUTES/"divider/detours.py", "detours.py")
        mount(cmd, HERE/"move.py", "move.py")
        mount(cmd, args.archive/"td/20270101-066b90fb/yadan_monitor/default-1/inputs/top.adc", "pins")
        for name,group in CASES.items():
            if name.startswith("yadan_monitor/"):
                mount(cmd, args.original/group/name/"td/design.pnl", "history/"+name)
    script = "/options.py" if args.mode=="survey" else "/move.py"
    proc = run([*cmd, "--bind", args.out/"data", "/out", "/usr/bin/python3", "-SB", script, args.mode],
               args.out/"survey.log")
    save_report(args.out/"report.json",proc.stdout)
    require(proc.returncode == 0, "known sources")


def widen(args):
    cmd = base(args)
    for path,name in ((ROUTES/"tieoffs/e7/audit.py", "e7.py"),
                      (args.archive/"tdclock/5db6a3ee/training.json", "controls.json"),
                      (args.archive/"tdclock/217761e7/constants.json", "constants.json"),
                      (args.e5/"data/candidate.json", "e5.json"), (HERE/"widen.py", "widen.py")):
        mount(cmd,path,name)
    indices = range(162,233) if args.candidate else range(162)
    for i in indices:
        mount(cmd,args.history/f"data/{i}.bin",f"archive/{i}.bin")
        case = list(CASES)[i]
        mount(cmd,args.original/CASES[case]/case/"td/design.pnl",f"cases/{i}.pnl")
    if args.candidate:
        mount(cmd,args.candidate/"data/candidate.json","candidate.json")
    proc = run([*cmd,"--bind",args.out/"data","/out","/usr/bin/python3","-SB","/widen.py"],
               args.out/"check.log")
    save_report(args.out/"report.json",proc.stdout)
    require(proc.returncode == 0, "added selector bits")


def ownership(args):
    cmd = base(args)
    for path,name in ((args.archive/"tdcarry/modes-cal-2/data/controls.json","modes.json"),
                      (args.widened/"data/verified.json","a0.json"),
                      (args.e5/"data/candidate.json","e5.json"),
                      (args.final/"data/links.json","links.json"),
                      (args.final/"data/upgrade.json","upgrades.json"),
                      (HERE/"ownership.py","check_ownership.py")):
        mount(cmd,path,name)
    proc = run([*cmd,"/usr/bin/python3","-SB","/check_ownership.py"],args.out/"check.log")
    save_report(args.out/"report.json",proc.stdout)
    require(proc.returncode == 0,"A0/E5 mode ownership")


def review(args):
    cmd = base(args)
    for path, name in (
            (args.archive/"tdcarry/serial-inventory-1/data/ledger.json", "ledger.json"),
            (args.history/"data", "archive"),
            (args.history/"data/index.json", "index.json"),
            (args.e5/"data/candidate.json", "e5.json"),
            (HERE/"options.py", "options.py"),
            (HERE/"review.py", "review.py"),
            (HERE.parent/"aliases.py", "witness.py"),
            (ROUTES/"alias/alias.py", "alias.py"),
            (ROUTES/"alias/witness.py", "divider_witness.py"),
            (ROUTES/"divider/measure.py", "measure.py"),
            (ROUTES.parent/"tdclock/system_check.py", "system_check.py"),
            (args.original/"special-28e455b1"/TARGET/"td/design.pnl", "serial.pnl")):
        mount(cmd, path, name)
    for name, group in CASES.items():
        mount(cmd, args.original/group/name/"td/design.pnl", "history/"+name)
    if args.vendor:
        require(args.plans is not None, "requested detours")
        mount(cmd, args.plans/"data", "requested")
        mount(cmd, args.vendor, "vendor")
    if args.widened:
        mount(cmd,args.widened/"data/verified.json","a0.json")
    proc = run([*cmd, "--bind", args.out/"data", "/out", "/usr/bin/python3", "-SB", "/review.py",args.mode],
               args.out/"review.log")
    save_report(args.out/"report.json", proc.stdout)
    require(proc.returncode == 0, "independent selector checks")


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    sub = cli.add_subparsers(required=True, dest="mode")
    sub.add_parser("history").set_defaults(action=history)
    for mode in ("survey", "detours", "pairs"):
        s = sub.add_parser(mode)
        s.set_defaults(action=survey)
        s.add_argument("--history", type=Path, required=True)
    r = sub.add_parser("review")
    r.set_defaults(action=review)
    for key in ("history","e5","plans","vendor","widened"):
        r.add_argument("--"+key, type=Path, required=key in ("history","e5"))
    p = sub.add_parser("check-pairs")
    p.set_defaults(action=review)
    for key in ("history","e5","plans","vendor","widened"):
        p.add_argument("--"+key, type=Path, required=True)
    o = sub.add_parser("ownership")
    o.set_defaults(action=ownership)
    for key in ("final","e5","widened"):
        o.add_argument("--"+key, type=Path, required=True)
    w = sub.add_parser("widen")
    w.set_defaults(action=widen)
    for key in ("history","e5","candidate"):
        w.add_argument("--"+key, type=Path, required=key!="candidate")
    args = cli.parse_args()
    os.umask(0o077)
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    args.out.mkdir()
    (args.out/"data").mkdir()
    args.action(args)


if __name__ == "__main__":
    main()
