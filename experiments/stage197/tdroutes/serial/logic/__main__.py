"""Cross-check the observed function cells in a read-only offline namespace."""
from argparse import ArgumentParser
import os
import json
from pathlib import Path

from .....evidence_output import save_report
from ....td.reports import require
from ....tdclock.mesh import inspector
from ....tdcarry.joint import mount
from ....tdcarry.modes.history.__main__ import entries
from ....tdcarry.replay import calibration
from ....tdpins.compare import run
from ..__main__ import TARGET, REVISION

HERE = Path(__file__).resolve().parent


def sources(args):
    args.original = args.archive/"tddata"
    args.fields = args.archive/"tdhalves/d057b06b/fields.json"
    args.hand = args.original/"others-eede0e55/hand_blink/default-1/td"
    command = calibration(args)
    return command


def probes(args):
    cmd = inspector() if args.action == "probes" else sources(args)
    root = args.archive/"tdcarry"
    for group in ("training","test"):
        for lane in ("z0","z1"):
            tag = group+"_"+lane
            source = root/("select-"+group+"-2")/(lane+"-0")/"td"
            mount(cmd, source/"check.pnl", tag+".pnl")
            mount(cmd, root/"select-inputs-2"/group/(lane+"-0.adc"), tag+".adc")
            if args.action == "calibrate":
                mount(cmd, source/"design.bit", tag+".bit")
    if args.action == "calibrate":
        mount(cmd, args.captured, "observed")
        mount(cmd, args.inputs/"data", "plans")
        mount(cmd, HERE/"probes.py", "probes.py")
    return cmd


def plan(args):
    root = args.archive/"tdcarry"
    cmd = sources(args)
    mount(cmd,root/"modes-cal-2/data/controls.json","selectors.json")
    mount(cmd,args.calibrated/"data/auxiliary.json","auxiliary.json")
    mount(cmd,root/"serial-inventory-2/data/ledger.json","ledger.json")
    target = args.archive/"tddata/special-28e455b1"/TARGET
    mount(cmd,target/"td/design.pnl","serial.pnl")
    mount(cmd,target/"sample.json","sample.json")
    return cmd


def main():
    cli = ArgumentParser(description=__doc__)
    for key in ("archive","out"):
        cli.add_argument("--"+key,type=Path,required=True)
    actions = dict(probes=(probes,()),calibrate=(probes,("inputs","captured")),plan=(plan,("calibrated",)))
    sub = cli.add_subparsers(dest="action",required=True)
    for label, (_, opts) in actions.items():
        step = sub.add_parser(label)
        for arg in opts:
            step.add_argument("--"+arg,type=Path,required=True)
    args = cli.parse_args()
    os.umask(0o077)
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    require(args.out.parent == args.archive/"tdcarry" and args.out.name.startswith("serial-logic-"),"private directory")
    require(os.sched_getaffinity(0) == {3}, "taskset -c 3")
    args.out.mkdir()
    cmd = actions[args.action][0](args)
    dest = args.out/"data"
    dest.mkdir()
    mount(cmd,HERE/(args.action+".py"),"main.py")
    proc = run([*cmd,"--bind",dest,"/out","/usr/bin/python3","-SB","/main.py"],args.out/"worker.log")
    if proc.stdout:
        save_report(args.out/"report.json",proc.stdout)
    require(proc.returncode == 0,args.action)


if __name__ == "__main__":
    main()
