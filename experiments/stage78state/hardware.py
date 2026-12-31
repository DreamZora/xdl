"""Icarus drives both clocks in one vector after data and enables have settled."""
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .oracle import OUTPUTS, WIDTHS

FORMATS = ("v", "sv", "rtlil", "gates")


def checked(work, cmd):
    p = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=30)
    if p.returncode or p.stderr:
        raise ValueError(f"{cmd}: {p.returncode} {p.stdout[-360:]} {p.stderr[:360]}")
    return p.stdout


def bench(rows, mode):
    lines = ["module tb;"]
    for pin, width in WIDTHS.items():
        lines.append(f"reg [{width-1}:0] {pin};")
    lines.append("wire [8:0] " + ", ".join(OUTPUTS) + ";")
    lines.append("Pair dut(" + ", ".join(f".{k}({k})" for k in (*WIDTHS, *OUTPUTS)) + ");")
    lines.append("initial begin")
    lines.append("  rst_n = 1; nclk = 1; pclk = 0; #2;")
    for i, (_, inputs) in enumerate(rows, 1):
        # Settle everything except the asynchronous reset and the two clocks.
        for pin, width in WIDTHS.items():
            if pin not in ("nclk", "pclk", "rst_n"):
                lines.append(f"  {pin} = {width}'d{inputs[pin]};")
        clocks = f"{inputs['nclk']}{inputs['pclk']}"
        reset = inputs["rst_n"]
        if mode == "atomic":
            lines.append(f"  #3 {{nclk, pclk, rst_n}} = 3'b{clocks}{reset};")
        elif mode == "delta":
            # Settle combinational reset fan-in *before* clocks without
            # committing nonblocking updates of the two release flops.
            lines.append(f"  #3 rst_n = {reset}; #0 {{nclk, pclk}} = 2'b{clocks};")
        elif mode == "early":
            lines.append(f"  #2 rst_n = {reset}; #1 {{nclk, pclk}} = 2'b{clocks};")
        else:
            raise ValueError(mode)
        lines.append(f'  #2 $display("{i} %b %b %b %b", {", ".join(OUTPUTS)});')
    return "\n".join([*lines, "end", "endmodule", ""])


def run(work, fmt, design, rows, mode="delta"):
    # Keep each altered netlist and test executable out of the clean delivery.
    with TemporaryDirectory(dir=work) as tmp:
        return _simulate(Path(tmp), fmt, design, rows, mode)


def _simulate(work, fmt, design, rows, mode):
    source = "design." + ("il" if fmt in ("rtlil", "gates") else fmt)
    (work/source).write_text(design)
    if source.endswith(".il"):
        checked(work, ["yosys", "-q", "-p", "read_rtlil design.il; hierarchy -check -top Pair; "
                       "check -assert; write_verilog -noattr translated.v"])
        source = "translated.v"
    test = bench(rows, mode)
    (work/"tb.v").write_text(test)
    checked(work, ["iverilog", "-g2012" if fmt == "sv" else "-g2005", "-s", "tb",
                   "-o", "sim", source, "tb.v"])
    output = checked(work, ["vvp", "sim"])
    lines = output.splitlines()
    if len(lines) != len(rows):
        raise ValueError(f"{fmt}: expected {len(rows)} observations, got {len(lines)}")
    observed = []
    for i, line in enumerate(lines, 1):
        event, *words = line.split()
        if event != str(i) or any(len(w) != 9 or set(w)-set("01x") for w in words):
            raise ValueError(f"unexpected {fmt} output {line}")
        observed.append(dict(zip(OUTPUTS, words, strict=True)))
    return observed, dict(bench=sha256(test.encode()).hexdigest(), trace=sha256(output.encode()).hexdigest())


def first(expected, actual):
    for i, (want, got) in enumerate(zip(expected, actual, strict=True), 1):
        for name in OUTPUTS:
            if want[name] != got[name]:
                return dict(event=i, pin=name, expected=want[name], observed=got[name])
    return None


def remove_assertion(fmt, source):
    """Leave the synchronized release chain intact, break just the direct gate."""
    if fmt in ("v", "sv"):
        pattern = "if (rst_n && xumi$cells$ram$write"
        replacement = "if (xumi$cells$ram$write"
    else:
        pattern = r"connect \B \rst_n"
        replacement = r"connect \B 1'1"
    if source.count(pattern) != 1:
        raise ValueError(f"unexpected {fmt} raw assertion path")
    return source.replace(pattern, replacement)


def matrix(work, fmt, source, rows, expected, event):
    report = {}
    for fault in (False, True):
        design = remove_assertion(fmt, source) if fault else source
        for mode in ("atomic", "delta", "early"):
            observed, inputs = run(work, fmt, design, rows, mode)
            result = first(expected, observed)
            # A raw drive and a clock in one assignment expose the scheduling
            # race in Yosys' generated structural model. Preserve the failure.
            wrong = (mode != "early" and fault) or (mode == "atomic" and fmt in ("rtlil", "gates"))
            wanted = dict(event=event, pin="now_q", expected="110011110", observed="000000000")
            if result != (wanted if wrong else None):
                raise ValueError(f"{fmt} {mode} gate removed={fault}: {result}")
            label = mode + ("_fault" if fault else "")
            report[label] = dict(first=result, **inputs)
    return report
