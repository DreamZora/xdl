"""Only offline TD controls see the user's physical plan."""
from argparse import ArgumentParser
import os
from pathlib import Path

from .....evidence_output import save_report
from ....td.reports import require
from ....tdclock.mesh import inspector
from ....tdpins.compare import run
from ....tdcarry.joint import mount

HERE = Path(__file__).resolve().parent
LAYOUTS = {"data":"others-eede0e55/yadan_monitor/timing-1",
           "direct":"serial-78ce7a43/yadan_monitor/timing-6",
           "enable":"selectors-7aa78a44/yadan_monitor/default-15",
           "different":"routing-c12d9068/yadan_monitor/area-19"}


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("archive","out"):
        cli.add_argument("--"+name,type=Path,required=True)
    cli.add_argument("action",choices=("codes","remove","prepare","electrical","review","switches",
                                       "settings","release","common","calibrate","package","produce","verify"))
    cli.add_argument("--samples",type=Path)
    for field in ("review","absent","solid","codes","paths"):
        cli.add_argument("--"+field,type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    archive = args.archive.resolve(strict=True)
    out = args.out.resolve()
    require(out.parent == archive/"tdpads" and os.sched_getaffinity(0)=={3}, "fixed private directory")
    out.mkdir()
    (out/"data").mkdir()
    if args.action in ("package","produce","verify"):
        from .delivery import deliver
        return deliver(args,archive,out,LAYOUTS)
    cmd = inspector()
    for k,folder in LAYOUTS.items():
        mount(cmd,archive/"tddata"/folder/"td/design.pnl",k+".pnl")
    mount(cmd,archive/"tdroutes/clk-full-id-2/yadan_monitor/td/check.pnl","serial.pnl")
    mount(cmd,archive/"td/20270101-066b90fb/yadan_monitor/default-1/inputs/top.adc","serial.adc")
    mount(cmd,HERE/"controls.py","port_edits.py")
    worker = "port_edits"
    if args.action=="release":
        worker="release"
        mount(cmd,HERE/"release.py","release.py")
    if args.action in ("switches","settings","calibrate"):
        worker="inspect_pads"
        mount(cmd,HERE/"inspect.py","inspect_pads.py")
        mount(cmd,args.samples,"samples")
        for key,folder in LAYOUTS.items():
            mount(cmd,archive/"tddata"/folder/"td/design.bit",key+".bit")
        mount(cmd,archive/"tdroutes/clk-full-id-2/yadan_monitor/td/design.bit","serial.bit")
    if args.action=="common":
        worker="release"
        mount(cmd,HERE/"release.py","release.py")
        mount(cmd,HERE/"inspect.py","inspect_pads.py")
        mount(cmd,args.samples,"samples")
        mount(cmd,args.codes/"data/selected.json","sites.json")
        mount(cmd,archive/"tdcarry/serial-clocks-cuts-1","cuts")
        mount(cmd,archive/"tdcarry/serial-clocks-plans-1/data","plans")
        mount(cmd,archive/"tdcarry/serial-clocks-analyze-2/data/links.json","clock.json")
        mount(cmd,archive/"tdroutes/clk-full-id-2/yadan_monitor/td/design.bit","serial.bit")
        mount(cmd,archive/"tddata"/LAYOUTS["direct"]/"td/design.bit","direct.bit")
    if args.action=="calibrate":
        worker="calibrate"
        mount(cmd,HERE/"calibrate.py","calibrate.py")
        for key in ("review","absent","solid"):
            mount(cmd,getattr(args,key),key)
        mount(cmd,archive/"tdpads/training/model/fields.json","input.json")
        mount(cmd,archive/"tdcarry/transport-inv-train-2/data/fields.json","transport.json")
        mount(cmd,args.codes/"data/selected.json","codes.json")
    if args.action=="codes":
        worker="codebook"
        mount(cmd,HERE/"codebook.py","codebook.py")
        mount(cmd,args.samples/"data/fields.json","observed.json")
        mount(cmd,archive/"tdcarry/serial-inventory-1/data/ledger.json","ledger.json")
        mount(cmd,archive/"tdgraph/b919edc3/td/x0y0_x40y71_dr_object.dmp","graph")
    proc = run([*cmd,"--bind",out/"data","/out","/usr/bin/python3","-SB","/"+worker+".py",args.action],
               out/"log.txt")
    if proc.stdout:
        save_report(out/"report.json",proc.stdout)
    require(proc.returncode == 0,args.action)


if __name__=="__main__":
    main()
