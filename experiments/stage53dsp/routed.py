"""Replay UP5K routed connections using a scalar-to-vector DSP pin adapter."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import re
import shutil
import subprocess
import tomllib

from xdl_tools.iceio import replay
from xdl_tools.iceproduct import mode, routed
from ..stage53io import NATIVE, LEGACY
from .sim import HERE, BENCH, PAIRS, digest, dsp, require, vectors


def packed_pins(hard, original):
    """Bind only this multiply mode. A missing data pin is never generally zero."""
    require(hard["type"] == "ICESTORM_DSP" and original["type"] == "SB_MAC16"
            and hard["parameters"] == original["parameters"], "different DSP mode parameters")
    signed, width = mode(hard)
    pins = hard["connections"]
    directions = hard["port_directions"]
    require(pins.keys() == directions.keys(), "missing pin direction")
    buses = {}
    ext = "SIGN_EXT" if signed and width == 16 else "ZERO"
    for pin in ("A", "B", "O"):
        n = 32 if pin == "O" else 16
        bits = []
        for i in range(n):
            key = f"{pin}_{i}"
            require(directions[key] == ("output" if pin == "O" else "input"), key)
            conn = pins[key]
            if pin != "O" and i >= 8:
                source = original["connections"][pin]
                if ext == "ZERO":
                    require(conn == [] and source[i] == "0", f"expected open ZERO at {key}")
                    bits.append("0")
                    continue
                require(conn == pins[pin+"_7"] and source[i] == source[7],
                        f"wrong SIGN_EXT at {key}")
            require(len(conn) == 1 and type(conn[0]) is int, f"missing {key}")
            bits.extend(conn)
        buses[pin] = bits
    active = {f"{pin}_{i}" for pin, bits in buses.items() for i, b in enumerate(bits) if b != "0"}
    require({name for name, conn in pins.items() if conn} == active, "unexpected DSP connection")
    require(set(original["connections"]) == set(buses), "changed mapped ports")
    return dict(hard, type="SB_MAC16", connections=buses,
                port_directions=dict(A="input", B="input", O="output")), ext


def adapt(design, source, contract, policy, signed):
    top = design["modules"]["top"]
    original = dsp(source["modules"]["Product"]["cells"])
    expected = (signed, 8 if policy == "dual" else 16)
    name, *_ = routed(top, contract, policy, expected)
    out = deepcopy(design)
    cells = out["modules"]["top"]["cells"]
    cells[name], ext = packed_pins(cells[name], original)
    return out, name, ext


def verilog_bench():
    # Same drive/sampling sequence as sim.py. Log all differences instead of
    # stopping at the first one, including X/Z bit positions in either dialect.
    text = BENCH.read_text()
    for old, new in (
        ("Product dut(.*);", "top dut(.clk(clk), .rst(rst), .a(a), .b(b), .result(result));"),
        ("input string phase", "input [55:0] phase"),
        ("%s %04h %04h", "%0s %016b %016b"),
        ("                $fatal(1);\n", ""),
        ("PASS %0d %0d", "END %0d %0d"),
    ):
        require(text.count(old) == 1, f"bench drift: {old}")
        text = text.replace(old, new)
    return text


def export(work, design):
    (work/"packed.json").write_text(json.dumps(design, sort_keys=True))
    subprocess.run(["yosys", "-qp", "read_json packed.json; write_verilog -noattr routed.v"],
                   cwd=work, check=True, timeout=60)
    return work/"routed.v"
