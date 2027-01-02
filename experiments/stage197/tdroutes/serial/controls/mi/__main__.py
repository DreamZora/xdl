"""Prepare independent MI trials, then audit the direct TD implementation."""
from argparse import ArgumentParser
import os
from pathlib import Path

from ......evidence_output import save_report
from .....td.reports import require
from .....tdcarry.joint import mount
from .....tdclock.mesh import inspector
from .....tdpins.compare import run
from ....divider.__main__ import mounts, learn
from ....divider.probe import ARCHIVES
from .fixture import SITES
from .mutate import TRIALS, RESET, LOCAL

HERE = Path(__file__).resolve().parent


def main():
    cli = ArgumentParser(description=__doc__)
    for key in ("archive","out"):
        cli.add_argument("--"+key,type=Path,required=True)
    phase = cli.add_subparsers(required=True,dest="phase")
    phase.add_parser("prepare")
    phase.add_parser("reset")
    phase.add_parser("local")
    explicit = phase.add_parser("explicit")
    explicit.add_argument("--prepared",type=Path,required=True)
    explicit.add_argument("--history",type=Path,required=True)
    confirm = phase.add_parser("confirm")
    confirm.add_argument("--prepared",type=Path,required=True)
    confirm.add_argument("--vendor",type=Path,required=True)
    audit = phase.add_parser("verify")
    for key in ("sites","reloaded","target","state","history","sr","cross","replay"):
        audit.add_argument("--"+key,type=Path,required=True,nargs="+" if key=="sites" else None)
    args = cli.parse_args()
    os.umask(0o077)
    args.out=args.out.resolve()
    args.out.mkdir()
    args.archive=args.archive.resolve(strict=True)
    (args.out/"data").mkdir()
    args.action = learn
    cmd = mounts(args) if args.phase in ("verify","explicit","confirm") else inspector()
    mount(cmd,HERE/"mutate.py","mutate.py")
    names = {k.split("/")[1]:folder for folder,items in ARCHIVES for k in items if k.startswith("yadan_monitor/")}
    variants = {"reset":RESET, "local":LOCAL, "explicit":[], "confirm":[], "verify":[*TRIALS,*(RESET|LOCAL)]}
    for key in variants.get(args.phase,TRIALS):
        src = args.archive/"tddata"/names[key]/"yadan_monitor"/key/"td"
        mount(cmd,src/"design.pnl","plans/"+key)
        if args.phase=="verify":
            mount(cmd,src/"design.bit","bits/"+key)
    script="/mutate.py"
    if args.phase=="confirm":
        script="/confirm.py"
        mount(cmd,HERE/"confirm.py","confirm.py")
        mount(cmd,HERE/"read_sr.py","read_sr.py")
        mount(cmd,HERE.parents[3]/"tdclock/system_check.py","system_check.py")
        mount(cmd,args.prepared/"data","prepared")
        mount(cmd,args.vendor,"vendor")
        src = args.original/names["timing-23"]/"yadan_monitor/timing-23/td"
        mount(cmd,src/"design.bit","original.bit")
    if args.phase in ("verify","explicit"):
        mount(cmd,HERE/"read_sr.py","read_sr.py")
        mount(cmd,HERE.parents[3]/"tdclock/system_check.py","system_check.py")
        mount(cmd,HERE.parent/"fit.py","fit.py")
        mount(cmd,args.archive/"tdclock/217761e7/constants.json","constants.json")
        mount(cmd,args.archive/"tdclock/5db6a3ee/training.json","controls.json")
        mount(cmd,HERE.parent/"project.py","project.py")
        mount(cmd,HERE.parents[2]/"divider/measure.py","measure.py")
        mount(cmd,HERE.parents[2]/"divider/inspect_routes.py","inspect_routes.py")
        mount(cmd,args.history/"data/index.json","history.json")
        for i in range(233):
            mount(cmd,args.history/"data"/f"{i}.bin", f"images/{i}")
        original = args.original/names["timing-23"]/"yadan_monitor/timing-23"
    if args.phase=="explicit":
        script="/explicit.py"
        mount(cmd,HERE/"explicit.py","explicit.py")
        mount(cmd,args.prepared/"data/device.toml","device.toml")
        mount(cmd,original/"td/design.pnl","original.pnl")
    if args.phase=="verify":
        script="/analyze.py"
        for site in SITES:
            root, = [s/site for s in args.sites if (s/site).is_dir()]
            mount(cmd,root,"sites/"+site)
        mount(cmd,HERE/"analyze.py","analyze.py")
        mount(cmd,args.reloaded,"reloaded")
        mount(cmd,args.sr,"sr")
        mount(cmd,args.cross,"cross")
        mount(cmd,args.target,"target")
        mount(cmd,args.replay,"replay")
        mount(cmd,args.state/"data/book.json","book.json")
        for name in ("td/design.pnl","td/design.bit","td.log"):
            mount(cmd,original/name,"original/"+name)
    proc = run([*cmd,"--bind",args.out/"data","/out","/usr/bin/python3","-SB",script],args.out/"worker.log")
    save_report(args.out/"report.json",proc.stdout)
    require(proc.returncode==0,"serial MI "+args.phase)


if __name__=="__main__":
    main()
