"""Offline controls for the serial timing-23 clock segments."""
from argparse import ArgumentParser
import os
from pathlib import Path

from .....evidence_output import save_report
from ....td.reports import require
from ....tdclock.mesh import inspector
from ....tdcarry.joint import mount
from ....tddata.boards import PILOT, OTHERS, RESERVE, FRESH
from ....tdpins.compare import run
from ...alias.__main__ import GROUPS
from ..__main__ import TARGET

HERE = Path(__file__).resolve().parent
HISTORY = [("pilot-eede0e55",PILOT),("others-eede0e55",OTHERS),("reserve-7c96323e",RESERVE),
           ("fresh-8c07a164",FRESH),*GROUPS]


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("archive","out"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("action", choices=("survey",))
    args = cli.parse_args()
    args.out = args.out.resolve()
    args.archive = args.archive.resolve(strict=True)
    output = args.out
    carry = args.archive/"tdcarry"
    require(output.parent == carry and output.name.startswith("serial-clocks-"), "private output")
    require(os.sched_getaffinity(0) == {3}, "taskset -c 3")
    os.umask(0o077)
    output.mkdir()
    cmd = inspector()
    mount(cmd, carry/"serial-inventory-1/data/ledger.json", "ledger.json")
    mount(cmd, args.archive/"tddata/special-28e455b1"/TARGET/"td/design.pnl", "target.pnl")
    mount(cmd, args.archive/"tdgraph/b919edc3/td/x0y0_x40y71_dr_object.dmp", "full.dmp")
    mount(cmd, HERE/"survey.py", "survey.py")
    for folder,cases in HISTORY:
        for name in cases:
            if name != TARGET:
                mount(cmd, args.archive/"tddata"/folder/name/"td/design.pnl", "history/"+name)
    mount(cmd, args.archive/"td/20270101-066b90fb/yadan_monitor/default-1/inputs/top.adc", "serial.adc")
    data = output/"data"
    data.mkdir()
    proc = run([*cmd,"--bind",data,"/out","/usr/bin/python3","-SB","/"+args.action+".py"],output/"private.log")
    save_report(output/"report.json",proc.stdout)
    require(proc.returncode == 0, args.action)


if __name__ == "__main__":
    main()
