"""Self-authored small TD designs with the same top name and alternating pad assignments."""
import argparse
import json
import os
from pathlib import Path
from time import monotonic_ns

from ...evidence_output import save_report
from ..td.__main__ import execute
from ..td.reports import require

BODIES = {
    "low": "output y); assign y=1'b0;",
    "high": "output y); assign y=1'b1;",
    "direct": "input a, output y); assign y=a;",
    "enable": "input a, b, output y); assign y=b ? a : 1'bz;",
    "clock": "input clk, a, output reg y); always @(posedge clk) y<=a;",
    "registered": """input clk, a, b, c, output reg y);
        always @(posedge clk or posedge c)
            if (c) y<=1'b0; else if (b) y<=a;""",
}
INPUTS = dict(clk=34, a=2, b=3, c=4, d=5)
FLOW = """import_device eagle_s20.db -package EG4S20NG88 -speed NA
set_param flow thread 1
set_param place seed 1
read_hdl -file ./probe.v -top yadan_blink
read_adc ./probe.adc
optimize_rtl
optimize_gate
legalize_phy_inst
place
route
report_route_status -drc -file status.rpt
report_area -io_info -file route.area
write_pnl design.pnl -cro -v
bitgen -bit ./design.bit
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("out","td-root","license-dir"):
        parser.add_argument("--"+field,required=True,type=Path)
    kind = parser.add_mutually_exclusive_group()
    kind.add_argument("--inputs",action="store_true")
    kind.add_argument("--clocked",action="store_true")
    args = parser.parse_args()
    require(os.sched_getaffinity(0) == {3} and not any(args.out.resolve().is_relative_to(d.resolve())
            for d in (args.td_root,args.license_dir)), "isolated execution")
    os.umask(0o077)
    args.out.mkdir()
    failures = 0
    cases = dict(tie="output y); assign y=1'b1;",
                 wire="input a, output y); assign y=a;",
                 invert="input a, output y); assign y=~a;") if args.inputs else BODIES
    if args.clocked:
        cases = dict(simple="input clk, a, b, output reg y); always @(posedge clk) y<=a^b;",
                     reset="""input clk, a, b, c, d, output reg y);
                     always @(posedge clk or posedge c)
                         if (c) y<=1'b0; else if (d) y<=a^b;""")
    for mode, body in cases.items():
        inputs = {k:v for k,v in INPUTS.items() if k in body.split("output")[0].replace(","," ").split()}
        for pin in ((28,) if mode=="tie" else (23,27)):
            root = args.out/f"{mode}-{pin}"
            work = root/"td"
            work.mkdir(parents=True)
            text = f"module yadan_blink({body}\nendmodule\n"
            assignments = ({"y":28} if mode=="tie" else {"a":pin,"y":28}) if args.inputs else dict(inputs,y=pin)
            adc = "".join("set_pin_assignment {"+port+"} {LOCATION=P"+str(position)+"; IOSTANDARD=LVCMOS33;}\n"
                          for port, position in assignments.items())
            mounts = ["--bind", work, "/work", "--chdir", "/work",
                      "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
                      "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
                      "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
                      "--ro-bind", args.td_root, "/opt/td", "--ro-bind", args.license_dir, "/opt/td/license"]
            files = {"probe.adc":adc,"probe.v":text,"flow.tcl":FLOW}
            if args.clocked:
                files["probe.sdc"] = "create_clock -name clk -period 41.666666 [get_ports {clk}]\n"
                files["flow.tcl"] = FLOW.replace("optimize_rtl","read_sdc ./probe.sdc\noptimize_rtl")
            for file, value in files.items():
                save_report(root/file,value)
                mounts.extend(["--ro-bind", root/file, "/work/"+file])
            sample = dict(pins=assignments, steps=[])
            code = execute(root, sample, "td", mounts, ["/opt/td/bin/td.sh","-b","flow.tcl"],
                           monotonic_ns()+120_000_000_000)
            save_report(root/"sample.json",json.dumps(sample)+"\n")
            print(root.name,code,flush=True)
            failures += int(code != 0)
    return int(failures>0)


if __name__ == "__main__":
    raise SystemExit(main())
