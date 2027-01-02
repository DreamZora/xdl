"""Controlled option changes on the same user PNL; acquire only behind the private TD lock."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
from time import monotonic_ns

from ....evidence_output import save_report
from ...td.__main__ import execute
from ...td.reports import require

VERSIONS = (0, *(1 << i for i in range(8)), 0xa5, 0x3c, 0xff)
GROUPS = {
    "help": {"help": "bitgen -help"},
    "version": {"original": "", **{f"v{k:02x}": f"set_param bitgen version 0x{k:02X}"
                                   for k in VERSIONS}, "restore": "set_param bitgen version 0x00"},
    "pads": {k:"set_param bitgen unused_io_status "+k for k in ("pullup", "none", "pulldown", "keeper")}
            | {"restore": "set_param bitgen unused_io_status pullup"},
}


def run(args, name, command):
    root = args.out/name
    work = root/"td"
    work.mkdir(parents=True)
    script = """import_device eagle_s20.db -package EG4S20NG88 -speed NA
set_param flow thread 1
read_pnl ./original.pnl
read_adc ./original.adc
""" + command + "\nreport_param -detail\n"
    if args.group != "help":
        script += "write_pnl ./check.pnl -cro -v\nbitgen -bit ./design.bit\n"
    save_report(root/"flow.tcl", script)
    mounts = ["--bind", work, "/work", "--chdir", "/work",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", args.td_root, "/opt/td", "--ro-bind", args.license_dir, "/opt/td/license",
              "--ro-bind", root/"flow.tcl", "/work/flow.tcl",
              "--ro-bind", args.inputs/(args.design+".adc"), "/work/original.adc",
              "--ro-bind", args.inputs/(args.design+".pnl"), "/work/original.pnl"]
    sample = dict(case=name, steps=[])
    code = execute(root, sample, "td", mounts, ["/opt/td/bin/td.sh", "-b", "flow.tcl"],
                   monotonic_ns() + 120_000_000_000)
    save_report(root/"sample.json", json.dumps(sample, indent=2)+"\n")
    print(name, "TD exit", code, flush=True)
    return code


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("group", choices=GROUPS)
    parser.add_argument("--design", default="base", choices=("base", "hand_blink", "yadan_monitor"))
    for key in ("td-root", "license-dir", "out", "inputs"):
        parser.add_argument("--"+key, type=Path, required=True)
    args = parser.parse_args()
    require(args.group == "pads" or args.design == "base", "other designs only for unused pins")
    require(os.sched_getaffinity(0) == {3}, "pin this comparison to CPU 3")
    require(not any(args.out.resolve().is_relative_to(d.resolve()) for d in
                    (args.inputs, args.license_dir, args.td_root)), "separate output required")
    os.umask(0o077)
    args.out.mkdir()
    for name, command in GROUPS[args.group].items():
        status = run(args, name, command)
        if status and (args.group != "pads" or name in ("pullup", "restore")):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
