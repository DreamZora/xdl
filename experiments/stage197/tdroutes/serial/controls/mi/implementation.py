"""Run the original timing placement with additional reports after the original commands."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
from time import monotonic_ns

from ......evidence_output import save_report
from .....td.__main__ import HERE, STRATEGIES, execute
from .....td.reports import require

REPORTS = """
write_pnl design.pnl -cro -v
write_verilog ./route.v
set block [get_cells -filter {REF_NAME == EG_PHY_MSLICE} -verbose]
report_cells $block -connection -pin_loc
report_nets [get_nets *] -connection
"""


def main():
    cli = ArgumentParser(description=__doc__)
    for key in ("td-root", "license-dir", "out", "archive"):
        cli.add_argument("--"+key, type=Path, required=True)
    args = cli.parse_args()
    require(os.sched_getaffinity(0)=={4}, "pin this comparison to CPU 4")
    require(not any(args.out.resolve().is_relative_to(d.resolve()) for d in
                    (args.license_dir, args.td_root)), "separate output required")
    os.umask(0o077)
    args.out.mkdir()
    design = "yadan_monitor"
    source = args.archive/"td/20270101-066b90fb"/design/"timing-1/inputs"
    work = args.out/"td"
    work.mkdir()
    save_report(args.out/"flow.tcl", (HERE/"flow.tcl").read_text() + REPORTS)
    mounts = ["--bind", work, "/work", "--chdir", "/work",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", args.td_root, "/opt/td", "--ro-bind", args.license_dir, "/opt/td/license",
              "--ro-bind", args.out/"flow.tcl", "/work/flow.tcl"]
    for ext in ("v","adc","sdc"):
        mounts.extend(["--ro-bind",source/("top."+ext),"/work/top."+ext])
    syn, phy = STRATEGIES["timing"]
    for key,value in dict(GRADE="NA",MODEL=design,SYN=syn,PHY=phy,SEED="23").items():
        mounts.extend(["--setenv",key,value])
    sample = dict(case="timing-23", steps=[])
    code = execute(args.out, sample, "td", mounts, ["/opt/td/bin/td.sh", "-b", "flow.tcl"],
                   monotonic_ns() + 180_000_000_000)
    save_report(args.out/"sample.json", json.dumps(sample, indent=2)+"\n")
    require(code==0,"original implementation")


if __name__ == "__main__":
    main()
