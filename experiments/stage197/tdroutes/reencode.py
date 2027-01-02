"""Have TD check a supplied user PNL in a fresh offline project, checking whether actual routes survive."""
import argparse
import json
import os
from pathlib import Path
from time import monotonic_ns

from ...evidence_output import save_report
from ..td.__main__ import execute


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--mode", choices=("raw", "pins", "route", "place", "encode"), required=True)
    for field in ("td-root", "license-dir", "out", "inputs"):
        cli.add_argument("--" + field, type=Path, required=True)
    args = cli.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve())
           for p in (args.td_root, args.license_dir, args.inputs)):
        cli.error("keep results outside TD and the original observation")
    os.umask(0o077)
    files = [args.inputs] if args.inputs.is_file() else sorted(args.inputs.glob("*.pnl"))
    if not files:
        cli.error("provide a user PNL file or directory of prepared cases")
    args.out.mkdir()
    for source in files:
        root = args.out / source.stem
        work = root / "td"
        work.mkdir(parents=True)
        steps = []
        if args.mode != "raw":
            steps.append("read_adc ./original.adc")
        if args.mode == "place":
            steps.append("place -eco")
        if args.mode in ("place", "route"):
            steps.append("route -eco")
        if args.mode != "encode":
            steps.append("report_route_status -drc")
        save_report(root / "flow.tcl", """import_device eagle_s20.db -package EG4S20NG88 -speed NA
set_param flow thread 1
read_pnl ./original.pnl
""" + "".join(cmd+"\n" for cmd in steps) + """
write_pnl ./check.pnl -cro -v
bitgen -bit ./design.bit
""")
        adc = source.parent.parent / "truth.adc" if args.inputs.is_file() else source.with_suffix(".adc")
        mounts = ["--bind", work, "/work", "--chdir", "/work",
                  "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
                  "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
                  "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
                  "--ro-bind", args.td_root, "/opt/td", "--ro-bind", args.license_dir, "/opt/td/license",
                  "--ro-bind", root/"flow.tcl", "/work/flow.tcl",
                  "--ro-bind", adc, "/work/original.adc",
                  "--ro-bind", source, "/work/original.pnl"]
        sample = dict(case=source.stem, steps=[])
        status = execute(root, sample, "td", mounts, ["/opt/td/bin/td.sh", "-b", "flow.tcl"],
                         monotonic_ns() + 120_000_000_000)
        save_report(root / "sample.json", json.dumps(sample, indent=2) + "\n")
        print(source.stem, "TD exit", status, flush=True)
        if status:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
