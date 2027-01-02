"""Independent constant and dynamic output probes, in ordinary TD RTL mode."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
from time import monotonic_ns

from .....evidence_output import save_report
from ....td.__main__ import execute
from ....td.reports import require
from ....tdpads.static import FLOW, BODIES


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("out", "td-root", "license-dir"):
        cli.add_argument("--"+name,type=Path,required=True)
    args = cli.parse_args()
    require(os.sched_getaffinity(0)=={3} and not any(args.out.resolve().is_relative_to(p.resolve())
            for p in (args.td_root,args.license_dir)), "fixed offline host")
    os.umask(0o077)
    args.out.mkdir()
    faults = 0
    for name in ("high","low","direct","enable"):
        for pin in (52,51):
            work = args.out/f"{name}_{pin}"
            folder = work/"td"
            folder.mkdir(parents=True)
            pins = dict(y=pin)
            if name in ("direct","enable"):
                pins["a"] = 2
            if name=="enable":
                pins["b"] = 3
            adc = "".join("set_pin_assignment {"+port+"} {LOCATION=P"+str(location)+"; IOSTANDARD=LVCMOS33;}\n"
                          for port, location in pins.items())
            source = f"module yadan_blink({BODIES[name]}\nendmodule\n"
            command = ["--bind",folder,"/work","--chdir","/work",
                       "--ro-bind","/usr/bin","/usr/bin","--ro-bind","/usr/lib","/usr/lib",
                       "--ro-bind","/usr/lib64","/usr/lib64","--symlink","usr/bin","/bin",
                       "--symlink","usr/lib","/lib","--symlink","usr/lib64","/lib64",
                       "--ro-bind",args.td_root,"/opt/td","--ro-bind",args.license_dir,"/opt/td/license"]
            for key,content in (("probe.adc",adc),("probe.v",source),("flow.tcl",FLOW)):
                save_report(work/key,content)
                command.extend(["--ro-bind",work/key,"/work/"+key])
            sample = dict(name=name,pin=pin,steps=[])
            code = execute(work,sample,"td",command,["/opt/td/bin/td.sh","-b","flow.tcl"],
                           monotonic_ns()+150_000_000_000)
            save_report(work/"sample.json",json.dumps(sample)+"\n")
            print(work.name,code,flush=True)
            faults += int(code != 0)
    return int(faults>0)


if __name__=="__main__":
    raise SystemExit(main())
