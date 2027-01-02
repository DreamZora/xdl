"""Local TD control only. Use a private directory outside the checkout."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
from time import monotonic_ns

from ...evidence_output import save_report
from ..td.__main__ import execute
from ..tdtruth.__main__ import HERE as TRUTH
from ..tddata.__main__ import LABELS
from .fixtures import CAL, TEST, FIELDS, SAMPLES, role, design, FIVE, PAIRS, func5


E_PIN = "set_pin_assignment {e} {LOCATION=P11; IOSTANDARD=LVCMOS33;}\n"


def collect(args, tile, field, name, value):
    place = "set_inst_assignment {element} {location = " + tile + f"z{field[0]}" + ";}\n"
    return build(args, args.out / tile / role(*field) / name,
                 design(*field, value), place, field[0] >= 2)


def build(args, root, verilog, extra_adc, lslice):
    work = root / "td"
    work.mkdir(parents=True)
    save_report(root/"probe.v", verilog)
    adc = (TRUTH/"truth.adc").read_text()
    save_report(root/"truth.adc", adc + extra_adc)
    flow = (TRUTH/"flow.tcl").read_text() + (TRUTH.parent/"tddata/routes.tcl").read_text()
    if lslice:
        flow = flow.replace("EG_PHY_MSLICE", "EG_PHY_LSLICE")
    save_report(root/"flow.tcl", flow)
    mounts = ["--bind", work, "/work", "--chdir", "/work",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", args.td_root, "/opt/td", "--ro-bind", args.license_dir, "/opt/td/license"]
    for f in ("flow.tcl", "probe.v", "truth.adc"):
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
    cli.add_argument("--group", choices=("first", "labels", "test", "logic5", "func5"), required=True)
    args = cli.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir)):
        cli.error("keep results outside TD")
    os.umask(0o077)
    args.out.mkdir()
    if args.group == "func5":
        for z, lane in PAIRS:
            place = "set_inst_assignment {element} {location = x3y54z" + str(z) + ";}\n"
            for name, value in FIVE.items():
                root = args.out / f"z{z}_{lane}" / name
                if build(args, root, func5(z, lane, value), E_PIN + place, True):
                    return 1
        return 0
    if args.group == "logic5":
        for value in ("A6C50962", "0962A6C5"):
            source = (TRUTH.parent/"tdhalves/logic5.v").read_text()
            source = "`define FUNCTION 32'h"+value+"\n"+source
            if build(args, args.out/value, source, E_PIN, True):
                return 1
        return 0
    cases = dict(first={"first": SAMPLES["first"]}, labels=LABELS, test=SAMPLES)
    for tile in (TEST if args.group == "test" else (CAL,)):
        for field in FIELDS:
            for name, value in cases[args.group].items():
                if collect(args, tile, field, name, value):
                    return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
