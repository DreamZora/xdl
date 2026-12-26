"""Drive only external pins. Compare both observations at every active edge."""
from time import perf_counter_ns

from ...syntax.check import packed
from ...syntax.verify_rtl import check_language, run


def bench(ports, count):
    inputs = {k: w for k, w in ports.inputs.items() if k != "clk"}
    declarations = [f"reg [{w-1}:0] {k};" for k, w in ports.inputs.items()]
    declarations.extend(f"wire [{w-1}:0] {k};" for k, w in ports.outputs.items())
    bindings = ", ".join(f".{k}({k})" for k in ports.inputs | ports.outputs)
    samples = "{" + ", ".join(inputs) + "}"
    outputs = "{" + ", ".join(ports.outputs) + "}"
    return inputs, f"""module tb;
    {' '.join(declarations)}
    {ports.name} dut({bindings});
    integer i;
    reg [{sum(inputs.values()) - 1}:0] pins [0:{count - 1}];
    initial begin
        clk = 0;
        $readmemb("pins.bin", pins);
        for (i = 0; i < {count}; i = i + 1) begin
            {samples} = pins[i]; #1;
            if (i > 0) $display("%b", {outputs});
            clk = 1; #1;
            $display("%b", {outputs});
            clk = 0; #1;
        end
        $display("PASS");
    end
endmodule
"""


def compare(case, text):
    lines = iter(text.splitlines())
    for sample, (_, after, before) in enumerate(case.rows, 1):
        for edge, expected in (("before", before), ("after", after)):
            if sample == 1 and edge == "before":
                continue  # Initial values before the first reset are undefined.
            got = next(lines, "")
            want = packed(case.ports.outputs, expected)
            if got == want:
                continue
            offset = 0
            for signal, width in case.ports.outputs.items():
                part = slice(offset, offset + width)
                if got[part] != want[part]:
                    raise ValueError(f"sample {sample} {edge}: {signal}={got[part]} expected {want[part]}")
                offset += width
            raise ValueError(f"sample {sample} {edge}: extra output")
    if next(lines, "") != "PASS" or next(lines, None) is not None:
        raise ValueError("extra output or incomplete trace")


def replay(path, case):
    start = perf_counter_ns()
    work = path.parent
    if path.stem == "input":
        check_language(work, path.suffix[1:], path.stem)
    inputs, testbench = bench(case.ports, len(case.rows))
    (work / "tb.v").write_text(testbench)
    (work / "pins.bin").write_text("".join(packed(inputs, r[0]) + "\n" for r in case.rows))
    language = "-g2012" if path.suffix == ".sv" else "-g2001"
    run(work, "iverilog", language, "-s", "tb", "-o", "sim", path.name, "tb.v", timeout=300)
    compare(case, run(work, "vvp", "sim", timeout=300))
    return perf_counter_ns() - start
