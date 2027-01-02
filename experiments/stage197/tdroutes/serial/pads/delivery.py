"""Run the independent pad projection with the existing Actions kit."""
import json
from pathlib import Path

from .....evidence_output import save_report
from .....stage133bind.sandbox import libs
from ....td.reports import require
from ....tdpins.compare import run
from ....tdcarry.joint import mount
from ....tdclock.mesh import inspector
from ..__main__ import REVISION, TARGET

HERE = Path(__file__).resolve().parent


def native(archive, prepared, out):
    kit = archive/"eg4-53313691404"
    require((kit/"revision.txt").read_text().strip()==REVISION,"Actions kit")
    save_report(out/"revision.txt",REVISION+"\n")
    exe = (kit/"xumi").resolve(strict=True)
    common = ["--ro-bind",exe,"/xumi",*libs([exe]),"--chdir","/work"]
    model = prepared/"data"
    p = run([*common,"--bind",out,"/work","--ro-bind",model/"device.toml","/part/device.toml",
             "/xumi","device","compile","/part","--out","pack"],out/"compile.log")
    require(p.returncode==0,"compile")
    outcomes = {}
    for name in ("base","ce","sr","both","cut","restore"):
        folder = out/name
        folder.mkdir()
        setting = "base" if name=="restore" else name
        result = run([*common,"--bind",folder,"/work","--ro-bind",out/"pack","/data",
                      "--ro-bind",model/(setting+".json"),"/pins.json",
                      "--ro-bind",HERE/"boundary.xum","/boundary.xum",
                      "/xumi","implement","/boundary.xum","--device-data","/data",
                      "--pins","/pins.json","--out","delivery","--seed","1"],folder/"log.txt")
        if name=="cut":
            require(result.returncode==1 and "E_IMPLEMENT" in result.stderr and
                    not (folder/"delivery").exists(),"severed route")
            outcomes[name]="E_IMPLEMENT"
        else:
            require(result.returncode==0 and json.loads(result.stdout)["implementation"]=="native",name)
            outcomes[name]="delivered"
    save_report(out/"status.json",json.dumps(outcomes)+"\n")


def deliver(args,archive,out,layouts):
    if args.action=="produce":
        return native(archive,args.samples.resolve(strict=True),out)
    cmd = inspector()
    mount(cmd,HERE/"boundary.py","boundary.py")
    mount(cmd,args.codes/"data/selected.json","selected.json")
    if args.action=="package":
        mount(cmd,HERE.parents[2]/"tddata/window.toml","window.toml")
        script = "/boundary.py"
    else:
        target = archive/"tddata/special-28e455b1"/TARGET
        mount(cmd,target/"td/design.bit","target.bit")
        mount(cmd,target/"td/design.pnl","target.pnl")
        mount(cmd,target/"sample.json","identity.json")
        mount(cmd,args.samples,"native")
        require((args.samples/"revision.txt").read_text().strip()==REVISION,"native revision")
        mount(cmd,HERE.parents[2]/"tdclock/fanout_check.py","fanout.py")
        mount(cmd,HERE/"verify.py","verify.py")
        mount(cmd,HERE/"controls.py","port_edits.py")
        mount(cmd,HERE/"inspect.py","inspect_pads.py")
        mount(cmd,HERE/"calibrate.py","calibrate.py")
        mount(cmd,args.paths,"paths")
        for name,folder in layouts.items():
            mount(cmd,archive/"tddata"/folder/"td/design.pnl",name+".pnl")
        script = "/verify.py"
    proc = run([*cmd,"--bind",out/"data","/out","/usr/bin/python3","-SB",script],out/"log.txt")
    if proc.stdout:
        save_report(out/"report.json",proc.stdout)
    require(proc.returncode==0,args.action)
