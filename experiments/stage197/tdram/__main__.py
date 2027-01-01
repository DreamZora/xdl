"""Collect private, offline EG4 mapping reports, using only TD's documented flow."""
import argparse
import json
import os
import re
from pathlib import Path
import shutil
from time import monotonic_ns

from ...evidence_output import save_report
from ..td.__main__ import execute
from ..td.reports import Rejected, report, require

HERE = Path(__file__).resolve().parent


def inspect(out, sample):
    """Use TD's pin table for RAM bits and its exported PAD connections for top ports."""
    log = report(out, "td.log")
    require("Build number = 6.2.3.218141" in log and
            'start command "import_device eagle_s20.db -package EG4S20NG88 -speed NA"' in log,
            "unexpected TD build or device")
    require(" ERROR:" not in log and "CRITICAL-WARNING:" not in log, "TD diagnostic")
    sample["warnings"] = sorted(set(re.findall(r"^([A-Z]+-\d+) WARNING:", log, re.M)))
    area = report(out / "td", "gate.area")
    counts = {k: int(v) for k, v in re.findall(r"^#(\w+)\s+(\d+)", area, re.M)}
    require("Model: tdp Device: EG4S20NG88" in area and
            dict(lut=0, reg=0, bram=0, bram32k=1, pad=60).items() <= counts.items(),
            "not a single 32K block with direct pads")
    props = dict(re.findall(r"^(\w+)\s+string\s+true\s+(\S+)", log, re.M))
    expected = dict(REF_NAME="EG_PHY_BRAM32K", MODE="DP16K", DATA_WIDTH_A="16", DATA_WIDTH_B="16",
                    REGMODE_A="NOREG", REGMODE_B="NOREG", WRITEMODE_A="NORMAL", WRITEMODE_B="NORMAL")
    require(expected.items() <= props.items(), "unexpected RAM mode")

    gate = report(out / "td", "gate.v")
    require(gate.count("EG_PHY_BRAM32K #(") == 1 and
            all(f".bytewe{p}(1'b0)" in gate for p in "ab"), "not a full-word write")
    # Restrict this reader to the observed simple, unregistered input/output pads.
    inputs = re.findall(r"\.ipad\((\S+)\),\s*\.di\(\\?([\w\[\]]+)\s*\)", gate)
    outputs = re.findall(r"\.do\(\{(?:open_n\d+,){3}\\?([\w\[\]]+)\s*\}\),\s*\.opad\((\S+)\)\);", gate)
    pads = {net: port for port, net in inputs}
    pads.update(outputs)
    require(len(inputs) == 43 and len(outputs) == 17 and len(pads) == 60, "untraced pads")
    wires = re.findall(r"^RUN-1001 :\s+\d+\s+\|\s+(\S+)\s+\|\s+(\S+)", log, re.M)
    pins = {pin: pads.get(net) for pin, net in wires}
    require(len(wires) == len(pins) == 100, "incomplete RAM pin report")

    selected = {}
    for side in "ab":
        we = pins.get("we" + side)
        require(we in ("write_a", "write_b"), "write enable is not a direct input")
        logical = we[-1]
        selected[logical] = side
        nets = {"clk" + side: "clk", "cs" + side: "enable_" + logical}
        for i in range(11):
            nets[f"addr{side}[{i}]"] = f"addr_{logical}[{i}]"
        for i in range(16):
            nets[f"di{side}[{i}]"] = f"data[{i}]"
            if logical == "a":
                nets[f"do{side}[{i}]"] = f"result_a[{i}]"
        if logical == "b":
            nets[f"do{side}[0]"] = "result_b_bit"
        require(nets.items() <= pins.items(), "inconsistent clock, select, address or data assignment")
    require(set(selected) == set("ab"), "duplicated physical port")
    sample["logical_to_physical"] = selected
    # Omission is not an assertion about a default level.
    muxes = {key: props.get(key) for key in ("CSAMUX", "CSBMUX", "WEAMUX", "WEBMUX")}
    for key, value in muxes.items():
        actual = re.findall(rf'\.{key}\("(\w+)"\)', gate)
        require(actual == ([] if value is None else [value]), "property and netlist differ")
    sample["explicit_muxes"] = muxes
    target = "WE" + selected["b"].upper() + "MUX"
    require(all(value == ("INV" if sample["inverted_b"] and key == target else None)
                for key, value in muxes.items()), "unexpected multiplexer settings")


def run(args, style, inverted):
    out = args.out / (style + ("-inverted" if inverted else "-direct"))
    out.mkdir()
    sample = dict(style=style, inverted_b=inverted, steps=[], physical_readback="not_run")
    work = out / "td"
    work.mkdir()
    defines = "`define TD_LOGICAL\n" if style == "logical" else ""
    if inverted:
        defines += "`define INVERT_B\n"
    save_report(out / "input.v", defines + (HERE / "tdp.v").read_text())
    shutil.copyfile(HERE / "map.tcl", out / "map.tcl")
    mounts = ["--bind", work, "/work", "--chdir", "/work",
              "--ro-bind", out / "input.v", "/work/input.v",
              "--ro-bind", out / "map.tcl", "/work/map.tcl",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
              "--ro-bind", args.td_root, "/opt/td", "--ro-bind", args.license_dir, "/opt/td/license"]
    try:
        code = execute(out, sample, "td", mounts, ["/opt/td/bin/td.sh", "-b", "map.tcl"],
                       monotonic_ns() + 180_000_000_000)
        require(code == 0, "timeout" if code == 124 else "TD failed")
        inspect(out, sample)
        sample["status"] = "mapped"
    except Rejected as error:
        sample["status"] = str(error)
    except OSError as error:
        sample["status"] = "io_error"
        sample["errno"] = error.errno
    save_report(out / "sample.json", json.dumps(sample, indent=2) + "\n")
    print(out.name, sample["status"])
    return sample


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--td-root", type=Path, required=True)
    parser.add_argument("--license-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir)):
        parser.error("keep outputs separate from the installation and authorization")
    os.umask(0o077)
    try:
        args.out.mkdir()
    except OSError:
        parser.error("--out must be a fresh directory under an existing private parent")
    results = [run(args, style, inv) for style in ("inferred", "logical") for inv in (False, True)]
    if any(r["status"] != "mapped" for r in results):
        return 1
    for direct, inverted in (results[:2], results[2:]):
        if direct["logical_to_physical"] != inverted["logical_to_physical"]:
            print(direct["style"], "port permutation changed; no paired observation")
            return 1
    print("Both pairs checked. Raw physical write polarity: not_run")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
