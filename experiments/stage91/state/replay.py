"""Exercise emitted designs directly and after RTLIL to Verilog translation."""

import re
import subprocess


def require(condition, context):
    if not condition:
        raise ValueError(context)


def run(cwd, *args):
    result = subprocess.run(args, cwd=cwd, text=True, capture_output=True, timeout=20)
    require(result.returncode == 0, (args, result.returncode, result.stdout, result.stderr))
    return result.stdout


def testbench(case):
    ports = case.ports
    clocks = [p for p in ports if p.startswith("clk")]
    outputs = case.outputs.split()
    decl = [f"reg [{width - 1}:0] {p};" for p, width in ports.items()]
    for p, q in zip(outputs, case.events[0][1].split(), strict=True):
        decl.append(f"wire [{len(q) - 1}:0] {p};")
    module = re.search(r"module (\w+)", case.xumi)[1]
    pins = ", ".join(f".{name}({name})" for name in [*ports, *outputs])
    lines = ["module tb;", *decl, f"{module} dut({pins});", "initial begin"]
    if case.name == "phases":
        # X -> 0 is a Verilog negedge. Establish clock history while b is still X,
        # before the first concrete data, so the falling register stays unknown.
        lines.append("clk = 0; #1;")
    for values, _ in case.events:
        iv = dict(zip(ports, values, strict=True))
        lines.extend(f"{p} = {v};" for p, v in iv.items() if p not in clocks)
        if clocks:
            # Same instant, data and raw reset settled before a simultaneous edge group.
            bits = "".join(str(iv[p]) for p in clocks)
            lines.append("#0 {" + ",".join(clocks) + f"}} = {len(bits)}'b{bits};")
        lines.append('#1 $display("' + " ".join(["%b"] * len(outputs)) + '", ' + ", ".join(outputs) + ");")
    return "\n".join(lines + ["end", "endmodule", ""])


def replay(cwd, case, fmt, text):
    (cwd / "tb.v").write_text(testbench(case))
    circuit = "design." + fmt
    (cwd / circuit).write_text(text)
    if fmt in ("rtlil", "gates"):
        # No synth or opt. Keep Yosys Verilog backend handling of the raw cells explicit.
        run(cwd, "yosys", "-q", "-p", f"read_rtlil {circuit}; write_verilog -noattr translated.v")
        circuit = "translated.v"
    run(cwd, "iverilog", "-g2012" if fmt == "sv" else "-g2005", "-s", "tb", "-o", "design.vvp", "tb.v", circuit)
    actual = run(cwd, "vvp", "design.vvp").splitlines()
    require(len(actual) == len(case.events), (case.name, fmt, actual))
    for n, ((_, expected), got) in enumerate(zip(case.events, actual, strict=True), 1):
        require(got == expected, (case.name, fmt, n, expected, got))
