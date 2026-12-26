"""Replay both old Python RTL targets against the independent 8b expectations."""

from tempfile import TemporaryDirectory
from pathlib import Path

from ...syntax.check import packed
from ...syntax.frontend import compile_source
from ...syntax.verify_rtl import run, write_dut


def bits(word, width):
    if not 0 <= word["value"] <= word["known"] < (1 << width) or word["value"] & ~word["known"]:
        raise ValueError(f"invalid {width}-bit expected value {word}")
    return "".join(str((word["value"] >> bit) & 1) if word["known"] >> bit & 1 else "x"
                   for bit in reversed(range(width)))


def bench(case, count):
    inputs, outputs = case.ports
    width = sum(inputs.values())
    lines = ["module tb;", "logic clk;", "integer i;"]
    for kind, ports in (("logic", inputs), ("wire", outputs)):
        lines.extend(f"{kind} [{w-1}:0] {port};" for port, w in ports.items())
    fmt = " ".join("%b" for _ in outputs)
    args = ", ".join(outputs)
    return "\n".join(lines) + f"""
    {case.top} dut(.*);
    logic [{width-1}:0] data [0:{count-1}];
    initial begin
        $readmemb("inputs.bin", data);
        clk = 0;
        for (i = 0; i < {count}; i = i+1) begin
            {{{", ".join(inputs)}}} = data[i]; #1;
            $display("{fmt}", {args});
            clk = 1; #1;
            $display("{fmt}", {args});
            clk = 0; #1;
        end
    end
endmodule
"""


def compare(case, rows, trace):
    _, outputs = case.ports
    lines = trace.splitlines()
    if not rows or len(lines) != len(rows) * 2:
        raise ValueError(f"{case.name} expected {2 * len(rows)} samples, got {len(lines)}")
    for index, line in enumerate(lines):
        phase = ("before", "after")[index % 2]
        expected = rows[index // 2][phase]
        if expected is None:
            continue
        for (signal, width), actual in zip(outputs.items(), line.split(), strict=True):
            wanted = bits(expected[signal], width)
            if wanted != actual:
                return index // 2 + 1, phase, signal, wanted, actual
    return None


def replay(case, rows, rtl, target):
    inputs, _ = case.ports
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        write_dut(work, rtl, target)
        (work / "inputs.bin").write_text("".join(packed(inputs, r["inputs"]) + "\n" for r in rows))
        (work / "tb.sv").write_text(bench(case, len(rows)))
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", f"dut.{target}", "tb.sv")
        return compare(case, rows, run(work, "vvp", "sim"))


def verify(case, rows, source, expected=None):
    design = compile_source(source, case.params)
    for target in ("sv", "v"):
        actual = replay(case, rows, design.rtl(target=target), target)
        if actual != expected:
            raise ValueError(f"{case.name} {target}: expected first difference {expected}, got {actual}")
