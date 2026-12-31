"""Rebuild seed 41 and inject faults only at the recovered block's input pins."""
from pathlib import Path
import os
import re

from xumi_tools.coverage import require
from ..evidence import read_json
from ..stage33b.__main__ import digest, run
from ..stage36a.audit import elaborated
from ..stage66replay import ARCHIVE_REVISION, bench, socket
from ..stage66replay.decode import audit_route, replay
from ..stage66route import prepare, route
from . import CAPTURE

RAM = "ram40_3_5"


def rebuild(work, compiler, rows):
    prepare(work, compiler)
    layout = route(work, "seed41", 41)
    model = Path(os.environ["XUMI_ICE_ROOT"]) / "share/yosys/ice40/cells_sim.v"
    run(work, "icepack", layout / "design.asc", "chip.bin")
    evidence, baseline = replay(work, model, rows)
    evidence["route"] = audit_route(layout, work, evidence["site"])
    archive = read_json(ARCHIVE_REVISION, "experiments/stage66replay/results.json")
    require(evidence == archive["images"]["seed41"]["nominal"] and baseline == archive["nominal"],
            "different reconstruction or original trace")
    return evidence["files"] | {"model": digest(model), "stimulus": digest(work/"stimulus.txt")}


def monitor():
    """Sample active commands before nonblocking updates, then read the array after settling."""
    initial = bench(RAM)
    capture = ", ".join(f"dut.{RAM}.{p}" for p in CAPTURE)
    extra = f"""    reg [{sum(CAPTURE.values())-1}:0] command;
    reg [7:0] location;
    always @(posedge dut.{RAM}.WCLK) begin
        command <= {{{capture}}};
        location <= dut.{RAM}.WADDR[7:0];
    end
"""
    text = initial.replace("    initial begin", extra+"    initial begin")
    text = text.replace('"%0d %b %b %b"', '"%0d %b %b %b %b %b"')
    return text.replace(".RDATA});", f".RDATA}}, command, dut.{RAM}.memory[location]);")


def mutate(source, name):
    if name == "normal":
        return source
    pins = socket()

    def pin(key):
        return "pin_" + pins[key]

    def bus(key, positions):
        return "{" + ", ".join(pin(f"{key}[{i}]") for i in positions) + "}"

    clk, rst = pin("rx_clk"), pin("rx_rst")
    wiring = dict(re.findall(r"^  \.(WCLKE|WADDR|WDATA|MASK)\((.+)\),$", source, re.M))
    require(len(wiring) == 4 and source.count("SB_RAM40_4K #(") == 1, "different block")
    text = ""
    if name == "drop":
        changed = dict(WCLKE=wiring["WCLKE"] + " & !" + rst)
    else:
        if name == "repeat":
            enable, address, data = (wiring[k] for k in ("WCLKE", "WADDR", "WDATA"))
        else:
            require(name == "reset", "unknown injection")
            enable = f"{rst} & {pin('take')} & {pin('pending')}"
            address = "{3'b000, " + bus("cursor", reversed(range(8))) + "}"
            data = bus("sample", [int(f"{i:04b}"[::-1], 2) for i in reversed(range(16))])
        text = f"""reg extra = 0;
reg [10:0] extra_address;
reg [15:0] extra_data;
always @(posedge {clk}) begin
    extra <= {enable};
    extra_address <= {address};
    extra_data <= {data};
end
"""
        changed = dict(WCLKE=wiring["WCLKE"]+" | extra", MASK="extra ? 16'b0 : "+wiring["MASK"],
                       WADDR="extra ? extra_address : "+wiring["WADDR"],
                       WDATA="extra ? extra_data : "+wiring["WDATA"])
    for key, value in changed.items():
        old = f".{key}({wiring[key]})"
        require(source.count(old) == 1, f"ambiguous {key}")
        source = source.replace(old, f".{key}({value})")
    return source.replace("SB_RAM40_4K #(", text+"SB_RAM40_4K #(")


def simulate(work, name):
    netlist = name+".v"
    (work/netlist).write_text(mutate((work/"compiled.v").read_text(), name))
    run(work, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb",
        "-o", name+".vvp", netlist, "cells_sim.v", "monitor.v", log=name+".log")
    require(elaborated(work/(name+".vvp")) == {"SB_RAM40_4K": 1}, "missing hard block")
    trace = run(work, "vvp", name+".vvp")
    (work/(name+".txt")).write_text(trace)
    return trace
