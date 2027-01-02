"""Collect clock and reset controls in the existing private, offline TD runner."""
from argparse import ArgumentParser
from pathlib import Path
import os

import json
from time import monotonic_ns
from ...evidence_output import save_report
from ..td.__main__ import execute
from ..tdtruth.__main__ import HERE as TRUTH
from .fixtures import TRAIN, TEST, source, fixture, INFER, ordinary


def build(args, root, verilog, extra_adc, lslice):
    work = root / "td"
    work.mkdir(parents=True)
    save_report(root/"probe.v", verilog)
    adc = (TRUTH/"truth.adc").read_text()
    if args.group == "cross":
        adc = adc.replace("P4;", "SWAP;").replace("P5;", "P4;").replace("SWAP;", "P5;")
    save_report(root/"truth.adc", adc + extra_adc)
    flow = (TRUTH/"flow.tcl").read_text() + (TRUTH.parent/"tddata/routes.tcl").read_text()
    flow = flow.replace("read_adc ./truth.adc", "read_adc ./truth.adc\nread_sdc ./probe.sdc")
    sdc = "create_clock -name clk -period 41.666666 [get_ports {clk}]\n"
    if args.group in ("routed","routed-more"):
        sdc += "set_clock_route_enforce {clk_dup_1}\n"
    save_report(root/"probe.sdc", sdc)
    if args.group in ("behavior","unpacked"):
        flow = "".join(line for line in flow.splitlines(keepends=True) if "$block" not in line and not line.startswith("set block "))
    if lslice:
        flow = flow.replace("EG_PHY_MSLICE", "EG_PHY_LSLICE")
    if args.group == "unpacked":
        flow = flow.replace("read_hdl -file", "set_param gate pack_seq_in_io off\nread_hdl -file")
    save_report(root/"flow.tcl", flow)
    mounts = ["--bind", work, "/work", "--chdir", "/work",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", args.td_root, "/opt/td", "--ro-bind", args.license_dir, "/opt/td/license"]
    for f in ("flow.tcl", "probe.v", "truth.adc", "probe.sdc"):
        mounts.extend(["--ro-bind", root/f, "/work/"+f])
    sample = dict(case=root.name, steps=[])
    code = execute(root, sample, "td", mounts, ["/opt/td/bin/td.sh", "-b", "flow.tcl"],
                   monotonic_ns() + 120_000_000_000)
    save_report(root/"sample.json", json.dumps(sample, indent=2) + "\n")
    print(root.relative_to(args.out), "TD exit", code, flush=True)
    return code


def main():
    cli = ArgumentParser(description=__doc__)
    for name in ("td-root", "license-dir", "out"):
        cli.add_argument("--"+name, type=Path, required=True)
    cli.add_argument("--group", choices=("first", "train", "test", "behavior", "unpacked", "constant", "both", "complete", "third", "cross"), required=True)
    args = cli.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir)):
        cli.error("keep results outside TD")
    os.umask(0o077)
    args.out.mkdir()
    if args.group in ("behavior","unpacked"):
        pins = fixture("").split("set_inst_assignment")[0]
        for mask in INFER:
            if build(args, args.out/str(mask), ordinary(mask), pins, False):
                return 1
        return 0
    pairs = {"cross": (("x1y56", (0,1,2,3)),), "constant": (("x1y56", (1,2)),), "both": (("x3y54",(3,)),),
             "complete": (("x1y56",(3,)), ("x3y54",(1,2))), "third": (("x38y4",(1,2,3)),)}
    if args.group in pairs:
        for tile, words in pairs[args.group]:
            for z in range(4):
                site = tile+"z"+str(z)
                for word in words:
                    verilog = source(z, 0)
                    if word & 1:
                        verilog = verilog.replace('.CEMUX("CE")','.CEMUX("1")')
                    if word & 2:
                        verilog = verilog.replace('.SRMUX("SR")','.SRMUX("0")')
                    if build(args, args.out/site/str(word), verilog, fixture(site), z >= 2):
                        return 1
        return 0
    sites = ("x1y56",) if args.group != "test" else ("x3y54","x38y4")
    cases = TEST if args.group == "test" else (TRAIN[:1] if args.group == "first" else TRAIN[1:])
    for tile in sites:
        for z in range(4):
            site = tile+"z"+str(z)
            for mask in cases:
                folder = args.out / site / str(mask)
                if build(args, folder, source(z, mask), fixture(site), z >= 2):
                    return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
