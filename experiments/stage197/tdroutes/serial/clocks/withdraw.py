"""Withdraw just one clock user in a frozen joint graph, without mounting TD during production."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from .....evidence_output import save_report
from .....stage133bind.sandbox import libs
from ....td.reports import require
from ....tdclock.mesh import inspector
from ....tdpins.compare import run
from ....tdcarry.joint import mount
from ..__main__ import REVISION, TARGET

HERE = Path(__file__).resolve().parent
TRIALS = ("shared", "last", "leaf_cut", "tap_cut", "fixed_cut", "restore")


def work(cmd, action, out):
    proc = run([*cmd,"/usr/bin/python3","-SB","/users.py",action],out/(action+".log"))
    save_report(out/(action+".json"), proc.stdout)
    require(proc.returncode==0,action)


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("archive","out"):
        cli.add_argument("--"+name,type=Path,required=True)
    args = cli.parse_args()
    require(os.sched_getaffinity(0)=={3}, "taskset -c 3")
    archive = args.archive.resolve(strict=True)
    carry = archive/"tdcarry"
    out = args.out.resolve()
    require(out.parent==carry and out.name.startswith("serial-clocks-"),"private output")
    os.umask(0o077)
    out.mkdir()
    data = out/"inputs"
    data.mkdir()
    program = archive/"eg4-53313691404"
    baseline = carry/"serial-integrated-native-1"
    model = carry/"serial-integrate-1/data"
    require((program/"revision.txt").read_text().strip()==REVISION and
            (baseline/"revision.txt").read_text().strip()==REVISION,"revision")
    reader = inspector()
    mount(reader, HERE/"users.py", "users.py")
    mount(reader, carry/"serial-inventory-1/data/ledger.json","ledger.json")
    mount(reader, carry/"serial-clocks-analyze-2/data/links.json","links.json")
    for name in ("device.toml","base.json","base.xum"):
        mount(reader, model/name, name)
    work([*reader,"--bind",data,"/inputs"], "prepare", out)
    exe = program/"xumi"
    native = ["--ro-bind",exe,"/xumi",*libs([exe]),"--chdir","/work"]
    for case in TRIALS:
        trial = out/case
        trial.mkdir()
        source = data/(case+".xum") if case in ("shared","last") else model/"base.xum"
        pins = model/"base.json" if case=="restore" else data/(case+".json")
        proc = run([*native, "--bind",trial,"/work","--ro-bind",baseline/"pack","/part",
                    "--ro-bind",source,"/branches.xum","--ro-bind",pins,"/pins.json","/xumi","implement",
                    "/branches.xum","--device-data","/part","--pins","/pins.json","--seed","1",
                    "--out","delivery"],trial/"implement.log")
        if case.endswith("_cut"):
            require(proc.returncode==1 and "E_IMPLEMENT" in proc.stderr and
                    not (trial/"delivery").exists(),"incorrectly accepted "+case)
        else:
            require(proc.returncode==0 and json.loads(proc.stdout)["implementation"]=="native",case)
    mount(reader, baseline/"base/delivery","base")
    mount(reader, archive/"tddata/special-28e455b1"/TARGET/"td/design.bit","serial.bit")
    for case in TRIALS:
        mount(reader,out/case,case)
    mount(reader,program/"revision.txt","revision.txt")
    work(reader,"audit",out)


if __name__=="__main__":
    main()
