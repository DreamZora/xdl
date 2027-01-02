"""Single-edge studies off-design. The correction step sees the old graph, not its target image."""
from argparse import ArgumentParser
import os
from pathlib import Path

from .....evidence_output import save_report
from ....td.reports import require
from ....tdcarry.joint import mount
from ....tdclock.mesh import inspector
from ....tdpins.compare import run
from .__main__ import CASES,HERE,ROUTES,base


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("step",choices=("opens","calibrate","augment"))
    for name in ("archive","out","probes","vendor","calibration"):
        cli.add_argument("--"+name, type=Path, required=name in ("archive","out"))
    args = cli.parse_args()
    archive = args.archive.resolve(strict=True)
    root = archive/"tdcarry"
    out = args.out.resolve()
    require(out.parent==root and out.name.startswith("serial-source-"),"local private output")
    require(os.sched_getaffinity(0)=={3},"isolated host")
    os.umask(0o077)
    out.mkdir()
    data = out/"data"
    data.mkdir()
    if args.step=="augment":
        args.action = main
        cmd = base(args)
        mount(cmd,HERE.parent/"controls/project.py","project.py")
        mount(cmd,HERE.parent/"controls/fit.py","fit.py")
        mount(cmd,ROUTES/"divider/measure.py","measure.py")
        mount(cmd,ROUTES.parent/"tdclock/system_check.py","system_check.py")
    else:
        cmd = inspector()
        mount(cmd,ROUTES/"tiles.py","tiles.py")
    for name in {"opens",args.step}:
        mount(cmd,HERE/(name+".py"),name+".py")
    mount(cmd,ROUTES.parent/"tdcarry/modes/outside/probes.py","skip.py")
    if args.step!="augment":
        mount(cmd,root/"serial-source-archive-1/data/index.json","index.json")
        for label in ("c23-1","c23-2","c44-1"):
            for ext in ("pnl","adc"):
                mount(cmd,root/f"serial-source-plans-2/data/{label}.{ext}",f"inputs/{label}.{ext}")
            if args.step=="calibrate":
                mount(cmd,root/f"serial-source-vendor-1/{label}/td/design.bit",f"history/{label}.bit")
        for i,(case,group) in enumerate(CASES.items()):
            if case.startswith("yadan_monitor/"):
                mount(cmd,archive/"tddata"/group/case/"td/design.pnl",f"inputs/{i}.pnl")
            if args.step=="calibrate":
                mount(cmd,root/f"serial-source-archive-1/data/{i}.bin",f"history/{i}.bin")
    if args.step in ("calibrate","augment"):
        mount(cmd,root/"serial-clocks-halves-1/data/halves.json","coordinates.json")
    if args.step=="calibrate":
        mount(cmd,args.probes/"data","requested")
        mount(cmd,args.vendor,"vendor")
        mount(cmd,root/"modes-cal-2/data/controls.json","modes.json")
        mount(cmd,root/"modes-arc-fields-1/data/measurements.json","prior.json")
        mount(cmd,root/"serial-source-vendor-1","detours")
        mount(cmd,root/"serial-source-plans-2/data/plans.json","detours.json")
    if args.step=="augment":
        for name in ("ledger.json","device.toml"):
            mount(cmd,root/"serial-integrate-7/data"/name,name)
        mount(cmd,args.calibration/"data/choices.json","choices.json")
    result = run([*cmd,"--bind",data,"/out","/usr/bin/python3","-SB","/"+args.step+".py"],out/"log")
    save_report(out/"report.json",result.stdout)
    require(result.returncode==0,"single-switch study")


if __name__=="__main__":
    main()
