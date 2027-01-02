"""Request normal post-route exports for explicit and missing serial data pins."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
from time import monotonic_ns

from ......evidence_output import save_report
from .....td.__main__ import execute
from .....td.reports import require

SCRIPT = """import_device eagle_s20.db -package EG4S20NG88 -speed NA
set_param flow thread 1
read_pnl ./original.pnl
read_adc ./original.adc
write_pnl ./check.pnl -cro -v
write_verilog ./route.v
bitgen -bit ./design.bit
"""


def run(args, source):
    root = args.out/source.stem
    work = root/"td"
    work.mkdir(parents=True)
    save_report(root/"flow.tcl", SCRIPT)
    mounts = ["--bind", work, "/work", "--chdir", "/work",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", args.td_root, "/opt/td", "--ro-bind", args.license_dir, "/opt/td/license",
              "--ro-bind", root/"flow.tcl", "/work/flow.tcl",
              "--ro-bind", args.adc, "/work/original.adc",
              "--ro-bind", source, "/work/original.pnl"]
    sample = dict(case=source.stem, steps=[])
    code = execute(root, sample, "td", mounts, ["/opt/td/bin/td.sh", "-b", "flow.tcl"],
                   monotonic_ns() + 120_000_000_000)
    save_report(root/"sample.json", json.dumps(sample, indent=2)+"\n")
    print(source.stem, "TD exit", code, flush=True)
    return code


def main():
    cli = ArgumentParser(description=__doc__)
    for key in ("td-root", "license-dir", "out", "inputs", "adc"):
        cli.add_argument("--"+key, type=Path, required=True)
    args = cli.parse_args()
    require(os.sched_getaffinity(0)=={4}, "pin this comparison to CPU 4")
    require(not any(args.out.resolve().is_relative_to(d.resolve()) for d in
                    (args.inputs, args.license_dir, args.td_root)), "separate output required")
    os.umask(0o077)
    args.out.mkdir()
    files = [args.inputs] if args.inputs.is_file() else sorted(args.inputs.glob("*.pnl"))
    require(files, "no trials")
    for source in files:
        require(run(args,source)==0,"serial MI reload")


if __name__ == "__main__":
    main()
