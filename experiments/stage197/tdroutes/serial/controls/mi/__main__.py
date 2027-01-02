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
from .mutate import TRIALS

HERE = Path(__file__).resolve().parent


def main():
    cli = ArgumentParser(description=__doc__)
    for key in ("archive","out"):
        cli.add_argument("--"+key,type=Path,required=True)
    phase = cli.add_subparsers(required=True,dest="phase")
    phase.add_parser("prepare")
    audit = phase.add_parser("verify")
    for key in ("sites","reloaded","target","state","history"):
        audit.add_argument("--"+key,type=Path,required=True,nargs="+" if key=="sites" else None)
    args = cli.parse_args()
    os.umask(0o077)
    args.out=args.out.resolve()
    args.out.mkdir()
    args.archive=args.archive.resolve(strict=True)
    (args.out/"data").mkdir()
    args.action = learn
    cmd = inspector() if args.phase=="prepare" else mounts(args)
    mount(cmd,HERE/"mutate.py","mutate.py")
    names = {k.split("/")[1]:folder for folder,items in ARCHIVES for k in items if k.startswith("yadan_monitor/")}
    for key in TRIALS:
        src = args.archive/"tddata"/names[key]/"yadan_monitor"/key/"td"
        mount(cmd,src/"design.pnl","plans/"+key)
        if args.phase=="verify":
            mount(cmd,src/"design.bit","bits/"+key)
    script="/mutate.py"
    if args.phase=="verify":
        script="/analyze.py"
        for site in SITES:
            root, = [s/site for s in args.sites if (s/site).is_dir()]
            mount(cmd,root,"sites/"+site)
        mount(cmd,HERE/"analyze.py","analyze.py")
        mount(cmd,HERE.parents[3]/"tdclock/system_check.py","system_check.py")
        mount(cmd,HERE.parent/"fit.py","fit.py")
        mount(cmd,args.reloaded,"reloaded")
        mount(cmd,args.target,"target")
        mount(cmd,args.state/"data/book.json","book.json")
        mount(cmd,args.history/"data/index.json","history.json")
        original = args.original/names["timing-23"]/"yadan_monitor/timing-23"
        for name in ("td/design.pnl","td/design.bit","td.log"):
            mount(cmd,original/name,"original/"+name)
    proc = run([*cmd,"--bind",args.out/"data","/out","/usr/bin/python3","-SB",script],args.out/"worker.log")
    save_report(args.out/"report.json",proc.stdout)
    require(proc.returncode==0,"serial MI "+args.phase)


if __name__=="__main__":
    main()
