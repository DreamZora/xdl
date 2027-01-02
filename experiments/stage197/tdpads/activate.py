"""Only compare an independently selected pad group with the known matched divider."""
import argparse
import json
import os
from pathlib import Path

from ...evidence import read_bytes
from ...evidence_output import save_report
from ...stage133bind.sandbox import libs
from ..td.reports import require
from ..tdcarry.connected.__main__ import REVISION
from ..tdcarry.joint import CASES, mount
from ..tdclock.mesh import inspector
from ..tdpins.compare import run

HERE = Path(__file__).resolve().parent


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "candidate", "activation", "clocked", "out"):
        cli.add_argument("--"+name,type=Path,required=True)
    args = cli.parse_args()
    archive = args.archive.resolve(strict=True)
    out = args.out.resolve()
    carry = archive/"tdcarry"
    prior = carry/"connected-9"
    kit = archive/"eg4-53313691404"
    require(out.parent==archive/"tdpads" and os.sched_getaffinity(0)=={3},"private CPU3 window")
    require(all((item/"revision.txt").read_text().strip()==REVISION for item in (prior,kit)), "Actions build")
    os.umask(0o077)
    out.mkdir()
    data = out/"data"
    data.mkdir()
    save_report(out/"revision.txt",REVISION+"\n")
    save_report(out/"divider.xum",read_bytes(REVISION,"experiments/stage197/tdcarry/pins_only/divider.xum").decode())
    reader = inspector()
    for path,target in ((HERE/"selection.py","literal.py"),(HERE/"pad_window.py","pad_window.py"),
                        (HERE.parent/"tdcarry/whole/check.py","prior.py"),(HERE.parent/"tdcarry/whole/scope.py","scope.py"),
                        (prior/"data/device.toml","old.toml"),(args.activation/"data/extra.json","extra.json")):
        mount(reader,path,target)
    prep = run([*reader,"--bind",data,"/out","/usr/bin/python3","-SB","/pad_window.py","prepare"],out/"prepare.log")
    require(prep.returncode==0,"additional configuration")
    save_report(out/"inventory.json",prep.stdout)
    exe = kit/"xumi"
    tools = ["--ro-bind",exe,"/xumi",*libs([exe]),"--chdir","/work"]
    compiled = run(["--bind",out,"/work",*tools,"--ro-bind",data/"device.toml","/device/device.toml",
                    "/xumi","device","compile","/device","--out","pack"],out/"compile.log")
    require(compiled.returncode==0,"compile")
    for name,(key,init,clock,_) in (CASES | {"conflict":CASES["base"],"recover":CASES["base"]}).items():
        dest = out/name
        dest.mkdir()
        part = (data/"contradiction.toml","/part/device.toml") if name=="conflict" else (out/"pack","/part")
        result = run(["--bind",dest,"/work",*tools,"--ro-bind",*part,"--ro-bind",out/"divider.xum","/divider.xum",
                      "--ro-bind",prior/"data"/(clock+".json"),"/pins.json","/xumi","implement","/divider.xum",
                      "--pins","/pins.json","--device-data","/part","-P",f"KEY={key}","-P",f"INIT={init}",
                      "--seed","1","--out","delivery"],dest/"implement.log")
        if name=="conflict":
            require(result.returncode==1 and "E_IMPLEMENT" in result.stderr and not (dest/"delivery").exists(),"conflict")
        else:
            require(result.returncode==0 and json.loads(result.stdout)["implementation"]=="native",name)
    mount(reader,args.candidate/"data/candidate.json","candidate.json")
    mount(reader,args.clocked,"clocked")
    mount(reader,carry/"modes-outside-1/data/cross.json","correlation.json")
    mount(reader,prior,"baseline")
    mount(reader,out,"native")
    for name in CASES:
        mount(reader,carry/"join-td-1"/name/"td/design.bit","target/"+name+".bit")
    proc = run([*reader,"/usr/bin/python3","-SB","/pad_window.py","audit"],out/"audit.log")
    if proc.stdout:
        save_report(out/"report.json",proc.stdout)
    require(proc.returncode==0,"independent scope")


if __name__=="__main__":
    main()
