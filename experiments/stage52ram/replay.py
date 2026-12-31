"""Rebuild simulation programs in an isolated directory from checked HX artifacts."""
import json
from shutil import copyfile

from ..stage33b.__main__ import digest, run
from ..stage33b.audit import coverage
from ..stage39b import flow
from ..stage39b.shared import require, word
from ..stage42ecp.boundary import targeted
from . import hash_text, vectors


def compare(trace, expected, label):
    if trace == expected:
        return hash_text(trace)
    for a, b in zip(trace.splitlines(), expected.splitlines(), strict=True):
        require(a == b, f"{label} received {a} instead of {b}")
    raise ValueError(f"{label}: trailing bytes")


def guard(sub, model):
    # Match stage42ecp's simulation eligibility test and challenge it with
    # the library's own model-disable switch on the very same netlist.
    copyfile(model, sub/"cells_sim.v")
    for disabled in (0, 1):
        define = "-DBLACKBOX " if disabled else ""
        script = (f"read_verilog -defer {define}-DNO_ICE40_DEFAULT_ASSIGNMENTS "
                  "cells_sim.v mapped.v; hierarchy -simcheck -top Ram")
        name = "blackbox.log" if disabled else "simcheck.log"
        run(sub, "yosys", "-qp", script, log=name, status=disabled)
    errors = [line for line in (sub/"blackbox.log").read_text().splitlines() if line.startswith("ERROR:")]
    require(len(errors) == 1 and "\\SB_RAM40_4K'" in errors[0] and
            errors[0].endswith("is a blackbox/whitebox module."), "unrelated model failure")
    return dict(status="no_blackbox", disabled=errors[0])


def warm_restart(sub, model, active, expected):
    # Exercise all output drivers by reading just two untouched words. Check
    # their final capture before replaying the entire trace from a new reset.
    require(word(2) | word(43) == 0xffff, "warmup coverage")
    warm = sub/"warm"
    warm.mkdir()
    for filename in ("routed.v", "stimulus.txt"):
        copyfile(sub/filename, warm/filename)
    bench = (sub/"bench.sv").read_text()
    prefix = """#2 clk = 0;
        rst = 1; we = 0; re = 0; waddr = 0; wdata = 0; mask = 0; raddr = 0;
        #20 clk = 1; #20 clk = 0;
        rst = 0; re = 1; raddr = 2;
        #20 clk = 1; #20 clk = 0;
        raddr = 43;
        #20 clk = 1; #20 clk = 0;
        #20 clk = 1; #20 clk = 0;
        if ({q, delayed} !== 32'hedceedce) $fatal(1, "prelude capture");"""
    require(bench.count("#2 clk = 0;") == 1 and word(43) == 0xedce, "warmup")
    (warm/"bench.sv").write_text(bench.replace("#2 clk = 0;", prefix))
    return compare(flow.simulate(warm, "routed", model, active), expected, "warm SB_IO")


def execute(work, sub, depth, variant, compiler, model, row):
    sub.mkdir()
    fmt = variant.split("_")[-1]
    source = "ram."+fmt
    for path, checksum in row["sha256"].items():
        require(digest(work / path) == checksum, f"{path} changed before replay")
        copyfile(work / path, sub / path)
    for path in ("socket.sv", "chip.v", "routed.v", "mapped.v", "internal.sv"):
        copyfile(work / path, sub / path)
    if fmt == "il":
        run(sub, "yosys", "-qp", "read_rtlil ram.il; hierarchy -top Ram; check -assert; write_verilog -noattr il.v")
    require(digest(sub/source) == row["sha256"][source], "source mismatch")
    cells = json.loads((work / "mapped.json").read_bytes())["modules"]["Ram"]["cells"]
    require(coverage(cells, model.read_text()) == row["mapped"], "unexpected model coverage")
    eligibility = guard(sub, model)
    inputs, expected, checks = vectors(depth)
    (sub/"stimulus.txt").write_text(inputs)
    (sub/"checks.jsonl").write_text(checks)
    n = len(inputs.splitlines())
    cmd = [compiler, "Ram.xum", "--image", "DATA=data.hex", "--sim", "checks.jsonl", "--batch-size", "67"]
    log = run(sub, *cmd)
    lines = log.splitlines()
    require(len(lines) == n+1 and json.loads(lines[-1]) ==
            dict(samples=n, checked=n, engine="interpreter", status="ok"), "incomplete simulation")
    for i, (given, want) in enumerate(zip(lines[:-1], checks.splitlines(), strict=True), 1):
        req = json.loads(want)
        require(json.loads(given) == dict(sample=i, after=req["expect"], before=req.get("before")),
                f"bad Xumi sample {i}")
    blocks = row["mapped"]["SB_RAM40_4K"]
    active = dict(row["physical"], SB_RAM40_4K=blocks)
    require(active["ICESTORM_RAM"] == blocks == depth//256, "RAM count")
    records = {}
    for label, counts in [(fmt, {}), ("mapped", row["mapped"]), ("internal", active),
                          ("chip", {"SB_RAM40_4K": blocks})]:
        records[label] = compare(flow.simulate(sub, label, model, counts), expected, label)
    # Keep the unmodified SB_IO model and check every non-initial bit.
    initial = flow.initial_output(sub, model, active)
    records["warm_io"] = warm_restart(sub, model, active, expected)
    probe, response = targeted()
    return dict(cycles=n, observations=2*n-1, inputs=hash_text(inputs), expected=hash_text(expected),
                model=eligibility,
                trace=records, interpreter=hash_text(log), raw_io=initial, bits=16*depth,
                original_masks=dict(inputs=hash_text(probe), output=hash_text(response),
                                    cycles=73, observations=145))
