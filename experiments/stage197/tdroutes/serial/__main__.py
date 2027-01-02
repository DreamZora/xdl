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
from ...tdpins.compare import run
from ..divider.__main__ import mounts

HERE = Path(__file__).resolve().parent
REVISION = "b8f04b7f200c143107c438f57d84cf327f44d7a753a3f26c6f08b3200cfb8757"
TARGET = "yadan_monitor/timing-23"


def worker(args):
    require(TARGET in SPECIAL and TARGET not in PILOT+OTHERS+RESERVE+FRESH+SERIAL+SWITCHES+SELECTORS+BOUNDARY,
            "training membership")
    args.action = worker
    cmd = mounts(args)
    target = args.archive/"tddata/special-28e455b1"/TARGET
    for path, name in ((target/"td/design.pnl","serial.pnl"), (target/"sample.json","sample.json"),
                       (HERE.parent/"union/combine.py","combine.py"), (HERE.parent/"union/decode.py","decode.py"),
                       (HERE.parent/"alias/witness.py","witness.py"), (HERE.parent/"divider/read.py","routes.py"),
                       (HERE/"branches.py","serial.py"), (HERE.parent.parent/"tddata/window.toml","window.toml")):
        mount(cmd,path,name)
    if args.step == "verify":
        require((args.production/"revision.txt").read_text().strip()==REVISION, "native revision")
        mount(cmd,HERE/"verify.py","serial_check.py")
        mount(cmd,args.production,"native")
        mount(cmd,target/"td/design.bit","serial.bit")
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
    steps.add_parser("prepare")
    steps.add_parser("produce").add_argument("--prepared", type=Path, required=True)
    steps.add_parser("verify").add_argument("--production", type=Path, required=True)
    args = cli.parse_args()
    args.archive = args.archive.resolve(strict=True)
    args.out = args.out.resolve()
    os.umask(0o077)
    args.out.mkdir()
    (produce if args.step == "produce" else worker)(args)


if __name__ == "__main__":
    main()
