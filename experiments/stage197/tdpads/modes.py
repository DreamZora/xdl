"""Run the official TD PNL controls in the same offline namespaces as the original lamp."""
import argparse
import os
from pathlib import Path

from ...evidence_output import save_report
from ..td.reports import require
from ..tdcarry.joint import mount
from ..tdclock.mesh import inspector
from ..tdpins.compare import run

HERE = Path(__file__).resolve().parent


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action",choices=("prepare","learn"))
    for name in ("archive","out"):
        cli.add_argument("--"+name,type=Path,required=True)
    cli.add_argument("--sample",type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    archive = args.archive.resolve(strict=True)
    out = args.out.resolve()
    require(out.parent==archive/"tdpads" and os.sched_getaffinity(0)=={3},"private CPU3 window")
    data = out/"data"
    out.mkdir()
    data.mkdir()
    cmd = inspector()
    for module in ("pads","pad_modes"):
        mount(cmd,HERE/(module+".py"),module+".py")
    original = archive/"tdroutes/clk-full-id-2/hand_blink/td"
    mount(cmd,original/"check.pnl","source.pnl")
    if args.action=="prepare":
        mount(cmd,archive/"td/20270101-066b90fb/hand_blink/default-1/inputs/top.adc","source.adc")
    else:
        mount(cmd,original/"design.bit","original.bit")
        mount(cmd,args.sample,"sample")
    proc = run([*cmd,"--bind",data,"/out","/usr/bin/python3","-SB","/pad_modes.py",args.action],out/"check.log")
    if proc.stdout:
        save_report(out/"report.json",proc.stdout)
    require(proc.returncode==0,args.action)


if __name__=="__main__":
    main()
