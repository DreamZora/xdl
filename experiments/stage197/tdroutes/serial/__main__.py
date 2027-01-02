"""Offline serial-monitor data projection. The producer never sees a vendor transfer."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.reports import require
from ...tdcarry.joint import mount
from ...tddata.boards import PILOT, OTHERS, RESERVE, FRESH, SERIAL, SWITCHES, SELECTORS, BOUNDARY, SPECIAL
from ...tddata.boards import ROUTING, OWNERSHIP
from ...tdpins.compare import run
from ..alias.__main__ import GROUPS
from ..divider.__main__ import mounts, learn

HERE = Path(__file__).resolve().parent
REVISION = "b8f04b7f200c143107c438f57d84cf327f44d7a753a3f26c6f08b3200cfb8757"
TARGET = "yadan_monitor/timing-23"


def extend(args):
    args.action = learn
    cmd = mounts(args)
    names = []
    for group, cases in (("routing-c12d9068",ROUTING),("ownership-99b982b4",OWNERSHIP),
                         ("special-28e455b1",SPECIAL)):
        for name in cases:
            if name == TARGET:
                continue
            names.append(name)
            td = args.original/group/name/"td"
            mount(cmd, td/"design.pnl","plans/"+name)
            mount(cmd, td/"design.bit","images/"+name)
    save_report(args.out/"files.json", json.dumps(names)+"\n")
    mount(cmd, args.out/"files.json","files.json")
    mount(cmd, args.candidate/"data/candidate.json","candidate.json")
    mount(cmd, HERE/"training.py","training.py")
    (args.out/"data").mkdir()
    proc = run([*cmd,"--bind",args.out/"data","/out","/usr/bin/python3","-SB","/training.py"],
               args.out/"worker.log")
    save_report(args.out/"report.json",proc.stdout)
    require(proc.returncode==0,"source review")


def probe(args):
    args.action = learn
    cmd = mounts(args)
    names = []
    primary = [("pilot-eede0e55",PILOT),("others-eede0e55",OTHERS),("reserve-7c96323e",RESERVE),
               ("fresh-8c07a164",FRESH)]
    if args.candidate:
        mount(cmd,args.candidate/"data/candidate.json","candidate.json")
    for folder, files in (GROUPS[4:] if args.candidate else primary+GROUPS[:4]):
        for name in files:
            if name == TARGET:
                continue
            names.append(name)
            td = args.original/folder/name/"td"
            mount(cmd,td/"design.pnl","plans/"+name)
            mount(cmd,td/"design.bit","images/"+name)
    save_report(args.out/"files.json",json.dumps(names)+"\n")
    mount(cmd,args.out/"files.json","files.json")
    mount(cmd,args.review/"data/extended.json","extended.json")
    mount(cmd,HERE/"probe.py","probe.py")
    mount(cmd,HERE.parent/"tieoffs/e7/audit.py","e7.py")
    mount(cmd,args.archive/"tdclock/5db6a3ee/training.json","controls.json")
    mount(cmd,args.archive/"tdclock/217761e7/constants.json","constants.json")
    (args.out/"data").mkdir()
    proc = run([*cmd,"--bind",args.out/"data","/out","/usr/bin/python3","-SB","/probe.py"],
               args.out/"worker.log")
    save_report(args.out/"report.json",proc.stdout)
    require(proc.returncode==0,"E5 review")


def worker(args):
    require(TARGET in SPECIAL and TARGET not in PILOT+OTHERS+RESERVE+FRESH+SERIAL+SWITCHES+SELECTORS+BOUNDARY,
            "training membership")
    args.action = worker
    cmd = mounts(args)
    if args.step == "inventory" or args.extras:
        mount(cmd,HERE/"ledger.py","ledger.py")
    if args.step != "inventory" and args.extras:
        require(args.aliases, "baseline required")
        mount(cmd,HERE/"integrate.py","integrate.py")
        if args.modes:
            mount(cmd,args.modes,"site-controls.json")
        if args.functions or args.registers:
            require(args.functions and args.registers and args.modes, "site and route controls required")
            mount(cmd,HERE/"sites.py","serial_sites.py")
            mount(cmd,args.functions,"functions.json")
            mount(cmd,args.registers,"registers.json")
        for i,path in enumerate(args.extras):
            mount(cmd,path,"extras/"+str(i)+".json")
        if args.constant:
            mount(cmd,args.constant,"constant.json")
        if args.periphery:
            mount(cmd,args.periphery,"periphery.json")
        if args.shared_wire:
            require(args.periphery,"clock trunk controls required")
            mount(cmd,args.shared_wire,"contact.json")
    if args.review:
        mount(cmd, args.review/"data/extended.json","extended.json")
    if args.aliases:
        require(args.review is not None, "review first")
        for i,(folder,cases) in enumerate(GROUPS):
            for name in cases:
                if name != TARGET:
                    group = "fit" if i<4 else "review"
                    mount(cmd,args.original/folder/name/"td/design.pnl",group+"/"+name)
        mount(cmd,HERE.parent/"alias/alias.py","alias.py")
        mount(cmd,HERE.parent/"alias/witness.py","divider_witness.py")
        mount(cmd,HERE/"aliases.py","witness.py")
    else:
        mount(cmd,HERE.parent/"alias/witness.py","witness.py")
    target = args.archive/"tddata/special-28e455b1"/TARGET
    for path, name in ((target/"td/design.pnl","serial.pnl"), (target/"sample.json","sample.json"),
                       (HERE.parent/"union/combine.py","combine.py"), (HERE.parent/"union/decode.py","decode.py"),
                       (HERE.parent/"divider/read.py","routes.py"),
                       (HERE/"branches.py","serial.py"), (HERE.parent.parent/"tddata/window.toml","window.toml")):
        mount(cmd,path,name)
    if args.step == "verify":
        require((args.production/"revision.txt").read_text().strip()==REVISION, "native revision")
        mount(cmd,HERE/"verify.py","serial_check.py")
        mount(cmd,args.production,"native")
        mount(cmd,target/"td/design.bit","serial.bit")
        if args.constant:
            require(args.variant, "independent variant required")
            mount(cmd,args.variant,"variant.bit")
        if args.previous:
            require((args.previous/"revision.txt").read_text().strip()==REVISION,"prior revision")
            mount(cmd,args.previous,"previous")
        if args.explicit:
            require(args.previous and args.functions and args.registers, "previous configuration required")
            cmd.extend(["--dir","/explicit"])
            if args.shared:
                mount(cmd,args.shared,"shared.json")
    dest = args.out/"data"
    dest.mkdir()
    proc = run([*cmd,"--bind",dest,"/out","/usr/bin/python3","-SB","/serial.py",args.step],
               args.out/"worker.log")
    save_report(args.out/"report.json",proc.stdout)
    require(proc.returncode==0, args.step)


def produce(args):
    kit = args.archive/"eg4-53313691404"
    require((kit/"revision.txt").read_text().strip()==REVISION, "Actions kit")
    exe = (kit/"xumi").resolve(strict=True)
    common = ["--ro-bind",exe,"/xumi",*libs([exe]),"--chdir","/work"]
    data = (args.prepared/"data").resolve(strict=True)
    out = args.out
    save_report(out/"revision.txt",REVISION+"\n")
    result = run([*common,"--bind",out,"/work","--ro-bind",data/"device.toml","/part/device.toml",
                  "/xumi","device","compile","/part","--out","pack"],out/"compile.log")
    require(result.returncode == 0, "compile network")
    statuses = {}
    for name in ("base","cut","prune","restore"):
        folder = out/name
        folder.mkdir()
        design = "prune.xum" if name == "prune" else "base.xum"
        pins = ("base" if name=="restore" else name)+".json"
        proc = run([*common,"--bind",folder,"/work","--ro-bind",out/"pack","/part",
                    "--ro-bind",data/design,"/branches.xum","--ro-bind",data/pins,"/pins.json",
                    "/xumi","implement","/branches.xum","--device-data","/part","--pins","/pins.json",
                    "--seed","1","--out","delivery"],folder/"implement.log")
        if name == "cut":
            require(proc.returncode == 1 and "E_IMPLEMENT" in proc.stderr and
                    not (folder/"delivery").exists(), "disconnected terminal")
            statuses[name] = "E_IMPLEMENT"
        else:
            require(proc.returncode == 0 and json.loads(proc.stdout)["implementation"] == "native",name)
            statuses[name] = "delivered"
    save_report(out/"status.json",json.dumps(statuses,indent=2)+"\n")


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--archive", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    steps = cli.add_subparsers(required=True,dest="step")
    steps.add_parser("review").add_argument("--candidate", type=Path, required=True)
    prepare = steps.add_parser("prepare")
    inventory = steps.add_parser("inventory")
    inventory.add_argument("--review", type=Path, required=True)
    inventory.set_defaults(aliases=True)
    inspect = steps.add_parser("probe")
    inspect.add_argument("--review", type=Path, required=True)
    inspect.add_argument("--candidate", type=Path)
    steps.add_parser("produce").add_argument("--prepared", type=Path, required=True)
    verify = steps.add_parser("verify")
    verify.add_argument("--production", type=Path, required=True)
    verify.add_argument("--previous", type=Path)
    verify.add_argument("--explicit",action="store_true",help="reject omitted writes against a prior site package")
    verify.add_argument("--shared",type=Path,help="independently located shared register selector")
    verify.add_argument("--variant",type=Path)
    for step in (prepare,verify):
        step.add_argument("--review", type=Path)
        step.add_argument("--aliases", action="store_true")
        step.add_argument("--extra",type=Path,action="append",dest="extras")
        step.add_argument("--modes",type=Path)
        step.add_argument("--functions",type=Path)
        step.add_argument("--registers",type=Path)
        step.add_argument("--constant",type=Path)
        step.add_argument("--periphery",type=Path)
        step.add_argument("--shared-wire",type=Path)
    args = cli.parse_args()
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    os.umask(0o077)
    args.out.mkdir()
    {"produce":produce, "review":extend, "probe":probe, "prepare":worker,
     "verify":worker, "inventory":worker}[args.step](args)


if __name__ == "__main__":
    main()
