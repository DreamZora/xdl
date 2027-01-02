"""Offline controls for the serial timing-23 clock segments."""
from argparse import ArgumentParser
import os
from pathlib import Path

from .....evidence_output import save_report
from ....td.reports import require
from ....tdclock.mesh import inspector
from ....tdcarry.joint import mount
from ....tddata.boards import PILOT, OTHERS, RESERVE, FRESH
from ....tdpins.compare import run
from ...alias.__main__ import GROUPS
from ..__main__ import TARGET

HERE = Path(__file__).resolve().parent
HISTORY = [("pilot-eede0e55",PILOT),("others-eede0e55",OTHERS),("reserve-7c96323e",RESERVE),
           ("fresh-8c07a164",FRESH),*GROUPS]


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("archive","out"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("action", choices=("survey","prepare","halves","leaves","analyze","verify"))
    for name in ("plans","observed","halves","leaves","prepared"):
        cli.add_argument("--"+name, type=Path)
    args = cli.parse_args()
    args.out = args.out.resolve()
    args.archive = args.archive.resolve(strict=True)
    output = args.out
    carry = args.archive/"tdcarry"
    require(output.parent == carry and output.name.startswith("serial-clocks-"), "private output")
    require(os.sched_getaffinity(0) == {3}, "taskset -c 3")
    os.umask(0o077)
    output.mkdir()
    cmd = inspector()
    mount(cmd, carry/"serial-inventory-1/data/ledger.json", "ledger.json")
    mount(cmd, args.archive/"tddata/special-28e455b1"/TARGET/"td/design.pnl", "target.pnl")
    mount(cmd, args.archive/"tdgraph/b919edc3/td/x0y0_x40y71_dr_object.dmp", "full.dmp")
    mount(cmd, HERE/"survey.py", "survey.py")
    mount(cmd, HERE/"prepare.py", "prepare.py")
    for folder,cases in HISTORY:
        for name in cases:
            if name != TARGET:
                mount(cmd, args.archive/"tddata"/folder/name/"td/design.pnl", "history/"+name)
    mount(cmd, args.archive/"td/20270101-066b90fb/yadan_monitor/default-1/inputs/top.adc", "serial.adc")
    if args.action == "halves":
        from ....tdcarry.replay import calibration
        args.original = args.archive/"tddata"
        args.fields = args.archive/"tdhalves/d057b06b/fields.json"
        args.hand = args.original/"others-eede0e55/hand_blink/default-1/td"
        cmd = calibration(args)
        mount(cmd, HERE/"halves.py","halves.py")
        mount(cmd, args.archive/"tdclock/5db6a3ee/training.json","controls.json")
        mount(cmd, carry/"modes-ingress-analysis-2/data/codes.json","m.json")
        mount(cmd, args.archive/"tdroutes/grid-own-99b982b4/model/inferred.json","trained.json")
        mount(cmd, carry/"serial-review-1/data/extended.json","reviewed.json")
        for key, group in (("x2y3","pair"), ("x3y2","x3y2-12"), ("x19y30","x19y30-12")):
            folder = "clk-mux-td-1" if group == "pair" else "clk-mux-td-2"
            for i in range(4):
                for file in ("check.pnl", "design.bit"):
                    mount(cmd, args.archive/"tdroutes"/folder/f"{group}-{i}"/"td"/file, f"samples/{key}/{i}/{file}")
        for folder,cases in HISTORY:
            for name in cases:
                if name != TARGET:
                    src = args.original/folder/name/"td"
                    mount(cmd, src/"design.pnl", "history/"+name)
                    mount(cmd, src/"design.bit", "images/"+name)
    if args.action == "leaves":
        mount(cmd, HERE/"leaves.py","leaves.py")
        mount(cmd, args.halves/"data/halves.json", "halves.json")
    if args.action == "analyze":
        mount(cmd, HERE/"leaves.py","leaves.py")
        mount(cmd, HERE/"analyze.py","analyze.py")
        mount(cmd, args.leaves/"data/links.json","links.json")
        mount(cmd, args.plans/"data", "plans")
        mount(cmd, args.observed, "observed")
        mount(cmd, carry/"transport-inv-train-2/data/fields.json", "entry.json")
        for folder,cases in HISTORY:
            for name in cases:
                if name != TARGET and name.startswith("yadan_monitor/"):
                    mount(cmd, args.archive/"tddata"/folder/name/"td/design.bit", "controls/"+name)
    if args.action == "verify":
        mount(cmd, HERE/"leaves.py","leaves.py")
        mount(cmd, HERE/"analyze.py","analyze.py")
        mount(cmd, carry/"serial-prepare-4/data/device.toml", "ordinary.toml")
        mount(cmd, carry/"serial-inventory-2/data/ledger.json", "next-ledger.json")
        mount(cmd, HERE/"verify.py","verify.py")
        mount(cmd, args.prepared/"data/links.json", "links.json")
        mount(cmd, args.archive/"tddata/special-28e455b1"/TARGET/"td/design.bit", "target.bit")
    data = output/"data"
    data.mkdir()
    proc = run([*cmd,"--bind",data,"/out","/usr/bin/python3","-SB","/"+args.action+".py"],output/"private.log")
    save_report(output/"report.json",proc.stdout)
    require(proc.returncode == 0, args.action)


if __name__ == "__main__":
    main()
