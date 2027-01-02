"""Collect multiplier controls through the licensed TD command line only."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
from time import monotonic_ns

from ...evidence_output import save_report
from ..td.__main__ import execute
from .fixtures import CASES, pins, rtl, physical


def collect(args, name):
    root = args.out/name
    work = root/"td"
    work.mkdir(parents=True)
    signs, mode = CASES[name]
    source = physical(name) if name.startswith(("raw_", "full_")) else rtl(signs, mode)
    if name.startswith("global_"):
        source = source.replace(".clk(clk)", ".clk(global_clk)").replace(
            ";\n", ";\n    wire global_clk;\n    EG_LOGIC_BUFG spine (.i(clk), .o(global_clk));\n", 1)
    save_report(root/"probe.v", source)
    adc = "".join(f"set_pin_assignment {{{key}}} {{LOCATION=P{pad}; IOSTANDARD=LVCMOS33;}}\n"
                  for key, pad in pins(mode).items())
    save_report(root/"probe.adc", adc)
    files = ["flow.tcl", "probe.v", "probe.adc"]
    sdc = ""
    if mode != "none":
        save_report(root/"probe.sdc", "create_clock -name clk -period 41.666666 [get_ports {clk}]\n")
        files.append("probe.sdc")
        sdc = "read_sdc ./probe.sdc"
    flow = (Path(__file__).parent/"flow.tcl").read_text().replace("@SDC", sdc)
    save_report(root/"flow.tcl", flow)
    mounts = ["--bind", work, "/work", "--chdir", "/work",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", args.td_root, "/opt/td", "--ro-bind", args.license_dir, "/opt/td/license"]
    for file in files:
        mounts.extend(["--ro-bind",root/file,"/work/"+file])
    sample = dict(case=name, steps=[])
    status = execute(root, sample, "td", mounts, ["/opt/td/bin/td.sh", "-b", "flow.tcl"],
                     monotonic_ns()+180_000_000_000)
    save_report(root/"sample.json", json.dumps(sample, indent=2)+"\n")
    print(name, "TD exit", status, flush=True)
    return status


def main():
    cli = ArgumentParser(description=__doc__)
    for field in ("td-root", "license-dir", "out"):
        cli.add_argument("--"+field, type=Path, required=True)
    cli.add_argument("--cases", nargs="+", choices=CASES, required=True)
    args = cli.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir)):
        cli.error("keep outputs separate from TD and license")
    os.umask(0o077)
    args.out.mkdir()
    for name in args.cases:
        if collect(args, name):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
