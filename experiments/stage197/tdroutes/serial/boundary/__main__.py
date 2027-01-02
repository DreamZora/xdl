"""Prepare right edge and logic-zone data-path evidence without target bits."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import subprocess

from .....evidence_output import save_report
from ....td.__main__ import BOX
from ....td.reports import require
from ....tdcarry.joint import mount
from ...divider.__main__ import mounts, learn
from ...edge.turns import ARCHIVES
from ..__main__ import TARGET

HERE = Path(__file__).resolve().parent


def main():
    cli = ArgumentParser(description=__doc__)
    for option in ("archive", "out"):
        cli.add_argument("--"+option, type=Path, required=True)
    cli.add_argument("action", choices=("inventory","learn","review","detours","pin","right","all"))
    for option in ("candidate","review","vendor"):
        cli.add_argument("--"+option, type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    p = args.archive/"tdcarry"
    require(args.out.parent==p and args.out.name.startswith("serial-boundary-"),"private output")
    args.out.mkdir()
    data = args.out/"data"
    data.mkdir()
    step = args.action
    args.action = learn
    command = mounts(args)
    mount(command, HERE/"check.py", "edge_check.py")
    mount(command, HERE/"evaluate.py", "evaluate.py")
    mount(command,HERE/"detours.py","detours.py")
    if step in ("detours","pin","all"):
        mount(command,args.original/"serial-78ce7a43/yadan_monitor/timing-6/td/design.pnl","first.pnl")
        mount(command,args.original/"selectors-7aa78a44/yadan_monitor/area-14/td/design.pnl","other.pnl")
        mount(command,args.archive/"td/20270101-066b90fb/yadan_monitor/default-1/inputs/top.adc","source.adc")
    if step in ("right","all"):
        mount(command, HERE/"links.py", "links.py")
        mount(command, p/"modes-taps-check-1/data/combined.json", "taps.json")
        for name,src in (("learn",args.candidate),("review",args.review)):
            for f in ("w2beg0","e6beg1","s6beg1","clk0","e7","prediction"):
                mount(command,src/"data"/(f+".json"),name+"/"+f+".json")
        if args.vendor:
            for label in ("first","first_restore","other","other_restore","key","start","turn","local"):
                for filename in ("sample.json","td.log","td/design.bit","td/check.pnl"):
                    mount(command,args.vendor/label/filename,"vendor/"+label+"/"+filename)
            for label,src in (("first","serial-78ce7a43/yadan_monitor/timing-6"),
                              ("other","selectors-7aa78a44/yadan_monitor/area-14")):
                mount(command,args.original/src/"td/design.bit",label+".bit")
    if args.candidate:
        mount(command, args.candidate/"data/prediction.json", "prediction.json")
    mount(command, HERE.parents[1]/"edge/longline.py", "longline.py")
    mount(command, HERE.parents[1]/"columns.py", "columns.py")
    mount(command, p/"serial-inventory-1/data/ledger.json", "ledger.json")
    mount(command, p/"serial-review-1/data/extended.json", "extended.json")
    mount(command, args.archive/"tdclock/5db6a3ee/training.json", "controls.json")
    mount(command, args.archive/"tdclock/217761e7/constants.json", "constants.json")
    mount(command, p/"tieoffs-e7-train-2/data/candidate.json", "e7.json")
    keys = [case for _, cases in ARCHIVES for case in cases if case!="yadan_blink/default-1"]
    save_report(args.out/"labels.json", json.dumps(keys)+"\n")
    mount(command, args.out/"labels.json", "labels.json")
    mount(command, p/"source-offsite-5/cases.json", "archive.json")
    for folder,cases in ARCHIVES:
        for case in cases:
            if step in ("detours","pin"):
                continue
            if case in ("yadan_blink/default-1", TARGET):
                continue
            i = str(keys.index(case))
            if (step=="learn" and int(i)>=161) or (step in ("review","right") and int(i)<161):
                continue
            mount(command, args.original/folder/case/"td/design.pnl", "history/"+i)
            if step!="inventory":
                mount(command, p/"source-offsite-5/samples"/i, "samples/"+i)
    task = subprocess.run(["prlimit","--cpu=180","--",*BOX,*command,"--bind",data,"/out",
                           "/usr/bin/python3","-SB","/edge_check.py",step], stdin=subprocess.DEVNULL,
                          env={"PATH":"/usr/bin:/bin"}, capture_output=True, text=True, timeout=1800)
    save_report(args.out/"report.json",task.stdout)
    save_report(args.out/"worker.log",task.stderr)
    require(task.returncode==0, "serial edge "+step)


if __name__=="__main__":
    main()
