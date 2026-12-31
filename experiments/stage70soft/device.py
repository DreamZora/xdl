"""Inspect the actual per-bit Q, D, C and E wiring and monitor every DFFE."""
import json
import os
import re
import subprocess
import sys

from xumi_tools.coverage import require
from xumi_tools.project.manifest import digest
from ..stage46i import LINE, ROOT
from ..stage52mapping.__main__ import portable_digests


def lanes(c, module):
    ports = module["ports"]
    data = ports["pixel" if c == LINE else "path"]["bits"]
    cells = {k: v["connections"] for k, v in module["cells"].items() if v["type"] == "SB_DFFE"}
    q = {v["Q"][0]: n for n, v in cells.items()}
    require(len(cells) == len(q) == c.depth*c.width, "missing or repeated storage pin")
    banks = ("line", "edge") if c == LINE else ("base", "paths")
    result, enables = [], set()
    for bank, depth in zip(banks, (c.low, c.high)):
        for address in range(depth):
            bits = module["netnames"][f"{bank}.xumi$cells${address}"]["bits"]
            require(len(bits) == len(set(bits)) == c.width, "missing row bit")
            for index, bit in enumerate(bits):
                require(bit in q, "no unique DFFE driver for storage bit")
                name = q.pop(bit)
                pins = cells[name]
                enable, = pins["E"]
                require(pins["C"] == ports["clk"]["bits"] and pins["D"] == [data[index]]
                        and type(enable) is int and enable not in enables, f"wrong DFFE pins {name}")
                result.append(name)
                enables.add(enable)
    require(not q, "unmatched storage pin")
    return result


def inject(text, names, width):
    """Insert fault selects at storage inputs only. Every external input stays fixed."""
    index = {name: i for i, name in enumerate(names)}
    seen = set()

    def edit(match):
        name, data, enable = match.groups()
        require(name in index and name not in seen, f"bad DFFE {name}")
        seen.add(name)
        i = index[name]
        return (match[0].replace(f".D({data})", f".D(tb.poke ? tb.data[{i%width}] : {data})")
                .replace(f".E({enable})", f".E(tb.poke ? tb.enable[{i}] : {enable})"))

    changed = re.sub(r"  SB_DFFE \\(\S+)  \(\n    \.C\(clk\),\n"
                     r"    \.D\(([^)]+)\),\n    \.E\(([^)]+)\)", edit, text)
    require(len(seen) == len(names), "unmatched DFFE in Verilog")
    return changed


def bench(c, names):
    def bus(pin):
        return "{"+", ".join(f"dut.\\{name} .{pin}" for name in reversed(names))+"}"
    inputs, outputs = c.ports
    decl = "\n".join(f"    wire [{w-1}:0] {k};" for k, w in (inputs | outputs).items())
    return f"""module tb;
{decl}
    reg clk = 0;
    reg poke;
    reg [{sum(inputs.values())-1}:0] stimulus;
    reg [{c.width-1}:0] data;
    reg [{len(names)-1}:0] enable, d, e;
    assign {{{", ".join(inputs)}}} = stimulus;
    {c.top} dut(.*);
    integer file, n = 0;
    initial begin
        file = $fopen("stimulus.txt", "r");
        while ($fscanf(file, "%b %b %h %h", stimulus, poke, enable, data) == 4) begin
            n = n+1;
            #2;
            e = {bus("E")};
            d = {bus("D")};
            clk = 1;
            #2;
            $display("%0d %b %h %h %h %b", n, {{{", ".join(inputs)}}}, e, d, {bus("Q")}, {{hit, {c.pin}}});
            clk = 0;
            #2;
        end
    end
endmodule
"""


def build(work, c, cmd, model, extension, *, policy=False):
    folder = "policy" if policy else "normal"
    out = work/folder
    compiler, *inputs = cmd
    args = [sys.executable, "-m", "xumi_tools", "extensions", "--extension", extension,
            "--locked", "ram.lock", "--run", "ice40.ram:map", "--", *inputs,
            "--compiler", compiler, "--logic", "--out", folder]
    proc = subprocess.run(args, check=True, cwd=work, capture_output=True, timeout=120,
                          env=dict(os.environ, PYTHONPATH=str(ROOT)))
    report = json.loads(proc.stdout)
    require(report["backend"] == "gates" and report["cells"]["SB_DFFE"] == c.width*c.depth
            and all(digest(out/k) == v for k, v in report["artifacts"].items()), "wrong mapping")
    module = json.loads((out/"mapped.json").read_bytes())["modules"][c.top]
    names = lanes(c, module)
    tb = out/"tb.v"
    tb.write_text(bench(c, names))
    targets = {folder: out/"mapped.v"}
    if not policy:
        targets["inject"] = out/"inject.v"
        targets["inject"].write_text(inject(targets["normal"].read_text(), names, c.width))
    for name, file in targets.items():
        subprocess.run(["iverilog", "-g2012", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb",
                        "-o", name+".vvp", tb, file, model], check=True, cwd=work, timeout=120)
    return dict(map=portable_digests(out, report), cells=report["cells"], bench=digest(tb),
                circuits={name: digest(file) for name, file in targets.items()})
