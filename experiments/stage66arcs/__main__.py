"""Compare every connected RAM pin against one explicit HX1K timing library."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from extensions.ice40.ram import arcs
from xumi_tools.coverage import decode, require
from xumi_tools.project.manifest import digest
from ..stage66route import SEEDS
from ..stage66route.__main__ import portable

ARCHIVE = Path(__file__).with_name("results.json")


def rejected(module, sdf, library, reason):
    try:
        arcs.verify(module, sdf, library)
    except ValueError as exc:
        require(str(exc).startswith("E_RAM_ARC: ") and reason in str(exc), (reason, exc))
        return
    raise AssertionError(f"accepted damaged input, expected {reason}")


def probes(module, sdf, library, model):
    """Damage a single arc at a time in the unmodified nextpnr delivery."""
    rows = [line for line in sdf.splitlines(keepends=True)
            if "(IOPATH RCLK RDATA_" in line or "(SETUPHOLD " in line
            and ("(posedge RCLK)" in line or "(posedge WCLK)" in line)]
    require(len(rows) == len(set(rows)) == 120, "unexpected RAM check inventory")
    for row in rows:
        reason = "missing SETUPHOLD" if "SETUPHOLD" in row else "missing IOPATH"
        rejected(module, sdf.replace(row, "", 1), library, reason)

    changes = {
        "units": ("(TIMESCALE 1ps)", "(TIMESCALE 1ns)", "1ps SDF"),
        "wrong_instance": ("(INSTANCE history.0.0_RAM)", "(INSTANCE other)", "missing SDF"),
        "clock_driver": (r"\$gbuf_rx_clk\$SB_IO_IN_\$glb_clk/GLOBAL_BUFFER_OUTPUT history.0.0_RAM/WCLK ",
                         r"\$gbuf_tx_clk\$SB_IO_IN_\$glb_clk/GLOBAL_BUFFER_OUTPUT history.0.0_RAM/WCLK ",
                         "driver mismatch"),
        "wrong_clock": ("WDATA_1) (posedge WCLK)", "WDATA_1) (posedge RCLK)", "wrong capture"),
        "wrong_edge": ("RADDR_4) (posedge RCLK)", "RADDR_4) (negedge RCLK)", "wrong capture"),
        "duplicate_input": ("(negedge MASK_2)", "(negedge MASK_1)", "duplicate check"),
        "duplicate_output": ("IOPATH RCLK RDATA_15 ", "IOPATH RCLK RDATA_14 ", "duplicate RAM"),
        "setup": ("RE) (posedge RCLK) (100:100:100)", "RE) (posedge RCLK) (100:100:101)",
                  "unexpected nextpnr"),
        "hold": ("WE) (posedge WCLK) (100:100:100) (0:0:0)",
                 "WE) (posedge WCLK) (100:100:100) (0:1:1)", "unexpected nextpnr"),
        "wrong_read_clock": ("IOPATH RCLK RDATA_0 ", "IOPATH WCLK RDATA_0 ", "unexpected or duplicate"),
        "read_fall": ("(2146:2146:2146) (2146:2146:2146)", "(2146:2146:2146) (2145:2146:2146)",
                      "clock-to-Q"),
    }
    for name, (before, after, reason) in changes.items():
        require(before in sdf, name)
        rejected(module, sdf.replace(before, after, 1), library, reason)

    label = model["instance"]
    block = module["cells"][label]
    pins = block["connections"]
    edits = {
        "READ_MODE": ("parameters", "READ_MODE", "01", "256x16"),
        "WRITE_MODE": ("parameters", "WRITE_MODE", "10", "256x16"),
        "NEG_CLK_R": ("parameters", "NEG_CLK_R", "1", "rising RAM"),
        "NEG_CLK_W": ("parameters", "NEG_CLK_W", "1", "rising RAM"),
        "read_clock": ("connections", "RCLK", pins["RE"], "one read/write clock"),
        "high_address": ("connections", "WADDR_10", pins["WE"], "expected unused"),
        "unconnected": ("connections", "WDATA_7", [], "connected scalar"),
        "short": ("connections", "RDATA_3", pins["RDATA_4"], "shorted read data"),
        "direction": ("port_directions", "MASK_8", "output", "pin inventory"),
    }
    for section, key, value, reason in edits.values():
        cell = block | {section: block[section] | {key: value}}
        bad = module | {"cells": module["cells"] | {label: cell}}
        rejected(bad, sdf, library, reason)
    bad = module | {"settings": module["settings"] | {"arch.type": "lp1k"}}
    rejected(bad, sdf, library, "expected HX1K")
    with TemporaryDirectory() as tmp:
        copy = Path(tmp) / library.name
        copy.write_bytes(library.read_bytes() + b"\n")
        rejected(module, sdf, copy, "unverified IceStorm")
    return dict(deleted=len(rows), mutations=sorted([*changes, *edits, "family", "library"]))


def grouped(rows):
    """Compress adjacent positions only after comparing *every* timing value."""
    result = {}
    for pin, data in rows.items():
        prefix, _, index = pin.partition("_")
        item = result.setdefault(prefix, dict(data, bits=[]))
        require(item == dict(data, bits=item["bits"]), f"asymmetric {pin}")
        item["bits"].append(int(index) if index else 0)
    for item in result.values():
        item["bits"].sort()
    return result


def check(routes, library):
    seeds = {}
    model = None
    for seed in SEEDS:
        folder = routes / f"seed{seed}"
        design, delays = folder / "routed.json", folder / "design.sdf"
        module = decode(design.read_bytes())["modules"]["top"]
        sdf = delays.read_text()
        current = arcs.verify(module, sdf, library)
        require(model is None or model == current, f"model mismatch on seed {seed}")
        model = current
        seeds[str(seed)] = dict(routed_portable_sha256=portable(design), sdf_sha256=digest(delays),
                                rejected=probes(module, sdf, library, current))
    for field in ("inputs", "outputs"):
        model[field] = grouped(model[field])
    return dict(model=model, seeds=seeds)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--routes", type=Path, required=True)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    result = check(args.routes, args.library)
    if args.compare:
        require(result == json.loads(ARCHIVE.read_text()), "different RAM arc evidence")
        print(f"{len(SEEDS)} HX1K RAM arc inventories match")
    else:
        print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
