"""Collect a self-contained RAM project with an explicitly authorized offline TD."""
import argparse
import json
import os
from pathlib import Path
import shutil
from time import monotonic_ns

from ...evidence_output import save_report
from ..td.__main__ import execute

HERE = Path(__file__).resolve().parent
CASES = ("sparse", "dense", "zero", "none", "missing", "restore")
LABELS = tuple(f"bit{k:02}" for k in range(14))


def inputs(out, case):
    init = "NONE" if case == "none" else "words.mif"
    save_report(out / "sample.v", f'`define INIT_SOURCE "{init}"\n' + (HERE / "sample.v").read_text())
    # Package-only test: these are not board connections.
    pins = {"clk": 34, "enable": 16, "write": 17}
    for bus, pads in (
        ("addr", [2, 3, 4, 5, 10, 11, 12, 13, 14]),
        ("data", [18, 19, 23, 27, 28, 29, 30, 31, 32, 33, 35, 37, 38, 39, 40, 41, 42, 45]),
        ("value", [47, 48, 49, 50, 51, 52, 54, 55, 57, 59, 60, 61, 62, 63, 64, 66, 75, 77]),
    ):
        pins.update({f"{bus}[{i}]": pad for i, pad in enumerate(pads)})
    adc = "".join(f"set_pin_assignment {{{port}}} {{LOCATION=P{n}; IOSTANDARD=LVCMOS33;}}\n"
                  for port, n in pins.items())
    save_report(out / "top.adc", adc)
    save_report(out / "top.sdc", "create_clock -name clk -period 41.666666 [get_ports {clk}]\n")
    shutil.copyfile(HERE / "flow.tcl", out / "flow.tcl")
    names = ["sample.v", "top.adc", "top.sdc", "flow.tcl"]
    if case not in ("none", "missing"):
        words = [0] * 512
        if case in LABELS:
            plane = LABELS.index(case)
            for i in range(len(words)):
                words[i] = sum((((18 * i + b + 1) >> plane) & 1) << b for b in range(18))
        elif case in ("sparse", "restore"):
            words[0], words[1], words[510], words[511] = 1, 256, 512, 131072
        elif case == "dense":
            state = 73
            for i in range(len(words)):
                state = (1664525 * state + 1013904223) & 0xffffffff
                words[i] = state >> 14
        entries = "".join(f"{i:03X} : {n:05X};\n" for i, n in enumerate(words))
        save_report(out / "words.mif", "DEPTH = 512;\nWIDTH = 18;\nADDRESS_RADIX = HEX;\n"
                    "DATA_RADIX = HEX;\nCONTENT BEGIN\n" + entries + "END;\n")
        names.append("words.mif")
    return names


def collect(args, case):
    out = args.out / case
    out.mkdir()
    work = out / "td"
    work.mkdir()
    mounts = ["--bind", work, "/work", "--chdir", "/work",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", args.td_root, "/opt/td", "--ro-bind", args.license_dir, "/opt/td/license"]
    for name in inputs(out, case):
        mounts += ["--ro-bind", out / name, "/work/" + name]
    sample = dict(case=case, steps=[])
    code = execute(out, sample, "td", mounts, ["/opt/td/bin/td.sh", "-b", "flow.tcl"],
                   monotonic_ns() + 180_000_000_000)
    save_report(out / "sample.json", json.dumps(sample, indent=2) + "\n")
    print(case, "TD exit", code, flush=True)
    return code


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--td-root", type=Path, required=True)
    cli.add_argument("--license-dir", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--labels", action="store_true", help="collect the 14 fixed location planes")
    args = cli.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir)):
        cli.error("keep outputs separate from the installation and authorization")
    os.umask(0o077)
    args.out.mkdir()
    for case in (LABELS if args.labels else CASES):
        code = collect(args, case)
        if code and (case != "missing" or code != 1):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
