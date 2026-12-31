"""Reference-vector replay and four-state differential checks at settled edges."""
import json
from pathlib import Path
import re

from ..stage33b.__main__ import digest, run
from ..stage36a.bypass.check import vectors
from ..stage36c import require, variant


HERE = Path(__file__).resolve().parent
FORMATS = ("v", "sv")
SIZES = ((1, 1), (8, 3), (16, 256), (65, 5))
MODES = ("rising", "falling", "none")


def parse(work, fmt, *files):
    run(work, "iverilog", "-g2012" if fmt == "sv" else "-g2001", "-tnull", *files)


def four_source(mode):
    source = variant("new", "mask").replace(" init DATA", "")
    sync = "sync rising(clk) reset high(rst)"
    if mode == "falling":
        source = source.replace(sync, "sync falling(clk) reset low(rst)")
    elif mode == "none":
        source = re.sub(r"(: (?:bit|uint\[W\]|uint\[bits\(D - 1\)\]))(?=,|\n)", r"\1 @mem", source)
        source = source.replace(sync, "domain mem = rising(clk) reset none\n    sync mem")
    return source


def four(work, baseline, candidate, mode):
    work.mkdir()
    (work/"Ram.xum").write_text(four_source(mode))
    files = {"Ram.xum": digest(work/"Ram.xum")}
    failures = {}
    for fmt in FORMATS:
        opts = ("Ram.xum", "-P", "W=1", "-P", "D=1", "--emit", fmt)
        normal, trial = (run(work, exe, *opts) for exe in (baseline, candidate))
        hold = "if (xumi$cells$ram$re) begin"
        require(normal.count("module Ram(") == 1 and trial.count(hold) == 1 and normal != trial,
                "expected two distinct implementations")
        ref, dut = f"ref.{fmt}", f"trial.{fmt}"
        (work/ref).write_text(normal.replace("module Ram(", "module Ref(", 1))
        (work/dut).write_text(trial)
        parse(work, fmt, ref, dut)
        files.update({name: digest(work/name) for name in (ref, dut)})
        cmd = ("iverilog", "-g2012", "-s", "tb", f"-Ptb.FALL={int(mode == 'falling')}",
               "-o", "sim", HERE/"four.sv", ref)
        run(work, *cmd, dut)
        log = run(work, "vvp", "sim")
        require(log.splitlines()[0] == "checked 327681", log[:400])
        # A broken read enable must spoil the held result after loading the old word.
        (work/"bad.v").write_text(trial.replace(hold, "if (1'b1) begin"))
        run(work, *cmd, "bad.v")
        fault = run(work, "vvp", "sim", status=1)
        first = re.search(r"post (\d+) ([01xz]) ([01xz])", fault)
        require(first and first[2] != first[3], fault[:300])
        failures[fmt] = dict(sample=int(first[1])+1, expected=first[2], actual=first[3])
    return dict(sha256=files, cycles_per_format=327681, read_enable_fault=failures)


def known(work, candidate, width, depth):
    work.mkdir()
    (work/"Ram.xum").write_text(variant("new", "mask"))
    count = vectors(work, width, depth)
    pins = ("rst", "re", "raddr", "we", "waddr", "wdata", "mask")
    with (work/"stim.txt").open("w") as out, (work/"vectors.jsonl").open() as stream:
        for line in stream:
            row = json.loads(line)
            values = [row["inputs"][k] for k in pins] + [row["expect"]["q"]]
            out.write(" ".join(f"{value:x}" for value in values)+"\n")
    args = (candidate, "Ram.xum", "-P", f"W={width}", "-P", f"D={depth}", "--image", "DATA=data.hex")
    summary = run(work, *args, "--sim", "vectors.jsonl", "--batch-size", "256").splitlines()[-1]
    require(json.loads(summary) == dict(status="ok", checked=count, samples=count, engine="interpreter"),
            "incomplete interpreter trace")
    files = {name: digest(work/name) for name in ("data.hex", "vectors.jsonl", "stim.txt")}
    for fmt in FORMATS:
        name = "trial."+fmt
        run(work, *args, "--emit", fmt, "-o", name)
        parse(work, fmt, name)
        files[name] = digest(work/name)
        run(work, "iverilog", "-g2012", "-s", "tb", f"-Ptb.W={width}",
            f"-Ptb.A={max(1, (depth-1).bit_length())}", "-o", "sim", HERE/"known.sv", name)
        log = run(work, "vvp", "sim")
        require(log.splitlines()[0] == f"checked {count}", log[:300])
    return dict(width=width, depth=depth, cycles=count, sha256=files)
