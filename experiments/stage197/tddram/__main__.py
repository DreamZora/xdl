"""Collect independent EG4 distributed memory controls under the normal TD isolation."""
from argparse import ArgumentParser
import os
from pathlib import Path

import json
from time import monotonic_ns
from ...evidence_output import save_report
from ..td.__main__ import execute
from ..tdtruth.__main__ import HERE as TRUTH
from .fixtures import CHECKS, LABELS, PADS, tables

HERE = Path(__file__).resolve().parent


def collect(args, case, rtl, adc):
    root = args.out/case
    work = root/"td"
    work.mkdir(parents=True)
    save_report(root/"probe.v", rtl)
    save_report(root/"truth.adc", adc)
    save_report(root/"clock.sdc", "create_clock -name clk -period 41.666666 [get_ports {clk}]\n")
    flow = (TRUTH/"flow.tcl").read_text() + (TRUTH.parent/"tddata/routes.tcl").read_text()
    flow = flow.replace("read_adc ./truth.adc", "read_adc ./truth.adc\nread_sdc ./clock.sdc")
    save_report(root/"flow.tcl", flow)
    mounts = ["--bind", work, "/work", "--chdir", "/work",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", args.td_root, "/opt/td", "--ro-bind", args.license_dir, "/opt/td/license"]
    for f in ("flow.tcl", "probe.v", "truth.adc", "clock.sdc"):
        mounts.extend(["--ro-bind", root/f, "/work/"+f])
    sample = dict(case=case, steps=[])
    code = execute(root, sample, "td", mounts, ["/opt/td/bin/td.sh", "-b", "flow.tcl"],
                   monotonic_ns() + 120_000_000_000)
    save_report(root/"sample.json", json.dumps(sample, indent=2)+"\n")
    print(case, "TD exit", code, flush=True)
    return code


def main():
    cli = ArgumentParser(description=__doc__)
    for field in ("td-root", "license-dir", "out"):
        cli.add_argument("--"+field, required=True, type=Path)
    runs = {"first": ("first",), "labels": LABELS, "checks": CHECKS,
            "placement": ("free", "edit", "blocked", "rollback")}
    cli.add_argument("--group", choices=runs, required=True)
    args = cli.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir)):
        cli.error("separate outputs required")
    os.umask(0o077)
    args.out.mkdir()
    adc = "".join(f"set_pin_assignment {{{pin}}} {{LOCATION=P{pad}; IOSTANDARD=LVCMOS33;}}\n"
                  for pin, pad in PADS.items())
    if args.group == "placement":
        for case in runs[args.group]:
            macros = "".join(f"`define D{i} 16'h{word:04X}\n" for i, word in enumerate(tables("first")))
            high = "E2D9" if case == "edit" else "62D9"
            rtl = macros + f"`define HIGH 16'h{high}\n" + (HERE/"sample.v").read_text().split("endmodule")[0]
            rtl = rtl.replace("output y,", "input e, f, output function_q, y,") + (HERE/"coexist.v").read_text()
            loc = "set_inst_assignment {rows_syn_1} {location=x1y19z0;}\n"
            loc += "set_inst_assignment {logic_cell} {location=x1y19z" + ("2" if case == "blocked" else "3")+";}\n"
            for port, number in (("e",14), ("f",16), ("function_q",32)):
                loc += f"set_pin_assignment {{{port}}} {{LOCATION=P{number}; IOSTANDARD=LVCMOS33;}}\n"
            status = collect(args, case, rtl, adc+loc)
            if status and case != "blocked":
                return 1
        return 0
    for case in runs[args.group]:
        macros = "".join(f"`define D{i} 16'h{word:04X}\n" for i, word in enumerate(tables(case)))
        rtl = macros + (HERE/"sample.v").read_text()
        if collect(args, case, rtl, adc):
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
