"""Separate route training, reconciliation with a prior graph and target-only verification."""
from argparse import ArgumentParser
import os
from pathlib import Path

from .....evidence_output import save_report
from ....td.reports import require
from ....tdcarry.joint import mount
from ....tdclock.mesh import inspector
from ....tdpins.compare import run
from ..sources.__main__ import CASES,TARGET

HERE = Path(__file__).resolve().parent


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("stage",choices=("probes","train","upgrade","read"))
    for name in ("archive","out","prepared","observed"):
        cli.add_argument("--"+name,type=Path,required=name in ("archive","out"))
    args = cli.parse_args()
    archive = args.archive.resolve(strict=True)
    carry = archive/"tdcarry"
    out = args.out.resolve()
    require(out.parent==carry and out.name.startswith("serial-residual-"),"private output")
    require(os.sched_getaffinity(0)=={3},"taskset -c 3")
    os.umask(0o077)
    out.mkdir()
    cmd = inspector()
    stage = args.stage
    for file in {"probes","survey",stage}:
        mount(cmd,HERE/(file+".py"),file+".py")
    history = carry/"serial-source-archive-1"
    if stage in ("probes","train"):
        mount(cmd,history/"cases.json","history.json")
        for i,(name,folder) in enumerate(CASES.items()):
            require(name!=TARGET,"target overlap")
            mount(cmd,archive/"tddata"/folder/name/"td/design.pnl",f"plans/{i}")
            if stage=="probes":
                mount(cmd,archive/"td/20270101-066b90fb"/name.split("/")[0]/"default-1/inputs/top.adc",f"adc/{i}")
            else:
                mount(cmd,history/f"data/{i}.bin",f"history/{i}")
    if stage in ("train","upgrade"):
        mount(cmd,carry/"serial-clocks-halves-1/data/halves.json","coordinates.json")
    if stage=="train":
        mount(cmd,history/"data/index.json","index.json")
        mount(cmd,args.observed,"observed")
        mount(cmd,args.prepared/"private","requested")
    if stage in ("upgrade","read"):
        for file,source in (("ordinary","serial-source-finish-1"),("control","serial-control-model-2")):
            mount(cmd,carry/source/"data/links.json",file+".json")
        mount(cmd,archive/"tdgraph/b919edc3/td/x0y0_x40y71_dr_object.dmp", "full.dmp")
        old = carry/"serial-integrate-7/data"
        mount(cmd,old/"device.toml","model.toml")
        mount(cmd,old/"ledger.json","ledger.json")
        mount(cmd,archive/"tddata/special-28e455b1"/TARGET/"td/design.pnl","target.pnl")
        mount(cmd,args.prepared/"private","previous")
    if stage=="read":
        mount(cmd,archive/"tddata/special-28e455b1"/TARGET/"td/design.bit","target.bit")
    private = out/"private"
    private.mkdir()
    proc = run([*cmd,"--bind",private,"/out","/usr/bin/python3","-SB","/"+stage+".py"],
               out/"private.log")
    save_report(out/"report.json",proc.stdout)
    require(proc.returncode==0,stage)


if __name__=="__main__":
    main()
