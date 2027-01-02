"""Audit existing EG4 serial observations without running any producer."""
from argparse import ArgumentParser
import os
from pathlib import Path

from .....evidence_output import save_report
from ....td.reports import require
from ....tdcarry.joint import mount
from ....tdclock.mesh import inspector
from ....tdpins.compare import run
from ..sources.__main__ import CASES, TARGET
from ..__main__ import REVISION

HERE = Path(__file__).resolve().parent


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive",type=Path,required=True)
    cli.add_argument("--out",type=Path,required=True)
    cli.add_argument("action",choices=("classify","audit","survey","series"))
    cli.add_argument("--classification",type=Path)
    cli.add_argument("--last",type=int,choices=(8,9,10,11))
    args = cli.parse_args()
    archive = args.archive.resolve(strict=True)
    carry = archive/"tdcarry"
    out = args.out.resolve()
    require(out.parent==carry and out.name.startswith("serial-residual-"),"private output")
    require(os.sched_getaffinity(0)=={3},"taskset -c 3")
    os.umask(0o077)
    out.mkdir()
    cmd = inspector()
    target = archive/"tddata/special-28e455b1"/TARGET/"td"
    mount(cmd,target/"design.pnl","subject.pnl")
    mount(cmd,target/"design.bit","subject.bit")
    mount(cmd,HERE/(args.action+".py"),"subject.py")
    mount(cmd,carry/"serial-integrate-7/data/device.toml","model.toml")
    mount(cmd,carry/"serial-integrate-7/data/ledger.json","ledger.json")
    programs = carry/"serial-integrated-native-7"
    mount(cmd,programs/"revision.txt","revision.txt")
    if args.action in ("classify","survey"):
        if args.action=="survey":
            mount(cmd,args.classification/"private/hypotheses.json","hypotheses.json")
        mount(cmd,programs/"base/delivery/image.bit","base.bit")
        for name,source in dict(coordinates="serial-clocks-halves-1/data/halves",
              globals="transport-inv-train-2/data/fields",arcs="modes-arc-fields-1/data/measurements",
              history="serial-source-archive-1/cases",idle="transport-policies-2/fields",
              enable="modes-enable-fields-2/data/words", clock="serial-clocks-analyze-2/data/links").items():
            mount(cmd,carry/(source+".json"),name+".json")
        for name,source in dict(constants="tdclock/217761e7/constants",
                trained="tdroutes/grid-own-99b982b4/model/inferred").items():
            mount(cmd,archive/(source+".json"),name+".json")
        for i,(name,folder) in enumerate(CASES.items()):
            require(name!=TARGET,"target appeared in the comparison set")
            mount(cmd,archive/"tddata"/folder/name/"td/design.pnl",f"plans/{i}")
            mount(cmd,carry/f"serial-source-archive-1/data/{i}.bin",f"history/{i}")
    else:
        for name,src in (("functions","serial-logic-plan-1/data/functions"),
                         ("registers","serial-state-2/data/extra")):
            mount(cmd,carry/(src+".json"),name+".json")
        mount(cmd,carry/"serial-integrate-5/data/device.toml","overlap.toml")
        mount(cmd,carry/"serial-integrate-6/data/device.toml","routes.toml")
        for name in ("base","prune","restore"):
            for file in ("report.json","layout.json","circuit.json","image.bit"):
                mount(cmd,programs/name/"delivery"/file,name+"/"+file)
    if args.action=="series":
        require(args.last is not None, "specify last merged observation")
        mount(cmd,HERE/"audit.py","serial_audit.py")
        for src,label in (("serial-boundary-exits-2/data/exits.json","exits"),
                          ("serial-boundary-mi-verify-1/data/extra.json","MI"),
                          ("serial-state-8/data/shared.json","shared")):
            mount(cmd,carry/src,label+".json")
        if args.last>=9:
            mount(cmd,carry/"serial-residual-upgrade-1/private/upgrade.json","expanded.json")
        if args.last>=10:
            mount(cmd,carry/"serial-source-augment-1/data/upgrade.json","ordinary.json")
            mount(cmd,carry/"serial-periphery-train-1/data/extra.json","peripheral.json")
        if args.last>=11:
            mount(cmd,archive/"tdpads/serial-common-2/data/extra.json","pad-clock.json")
            mount(cmd,carry/"serial-source-archive-1/cases.json","layouts.json")
            for i in range(233):
                mount(cmd,carry/f"serial-source-archive-1/data/{i}.bin",f"history/{i}")
        for number in range(8,args.last+1):
            mount(cmd,carry/f"serial-integrate-{number}/data/device.toml",f"model-{number}.toml")
            run_dir = carry/f"serial-integrated-native-{number}"
            mount(cmd,run_dir/"revision.txt",f"r{number}/revision.txt")
            for name in ("base","prune","restore"):
                for file in ("report.json","layout.json","circuit.json","image.bit"):
                    mount(cmd,run_dir/name/"delivery"/file,f"r{number}/{name}/{file}")
    private = out/"private"
    private.mkdir()
    proc = run([*cmd,"--bind",private,"/out","/usr/bin/python3","-SB","/subject.py",REVISION],
               out/"private.log")
    save_report(out/"report.json",proc.stdout)
    require(proc.returncode==0,args.action)


if __name__=="__main__":
    main()
