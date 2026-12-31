"""Replay the integrated external implementation both before and after synthesis."""
import re
import subprocess

from ..verify.formal import run
from ..verify.trials import validate


def bench(top, module, count):
    signals = []
    wires = {}
    for key, ports in [("reg", top.inputs), ("wire", top.outputs)]:
        for pin, width in ports.items():
            wires[pin] = f"pin{len(wires)}"
            signals.append(f"{key} [{width-1}:0] {wires[pin]};")
    connections = ", ".join(f".{port}({wire})" for port, wire in wires.items())
    inputs = ", ".join(wires[k] for k in top.data)
    outputs = ", ".join(wires[k] for k in top.outputs)
    if not inputs:
        raise ValueError("E_MODEL: no data inputs to replay")
    clock = wires.get(top.clock)
    sample = '  $display("Xumi %0d after %b", n+1, {' + outputs + '});'
    edge = ""
    init = ""
    if clock:
        init = f"{clock}=0;"
        edge = (f'if(n) $display("Xumi %0d before %b", n+1, {{{outputs}}});\n'
                f'    {clock}=1; #1;')
        sample += f"\n    {clock}=0; #1;"
    return f"""module XumiIpBench;
{chr(10).join(signals)}
{module} dut({connections});
reg [{sum(top.data.values())-1}:0] rows[0:{count-1}];
integer n;
initial begin
  $readmemb("pins.txt", rows);
  {init}
  for(n=0;n<{count};n=n+1) begin
    {{{inputs}}}=rows[n]; #1;
    {edge}
  {sample}
  end
  $finish;
end
endmodule
"""


def observe(work, module, files):
    for mode in (["-s", module, "-tnull"], ["-s", "XumiIpBench", "-o", "sim", "bench.sv"]):
        result = subprocess.run(["iverilog", "-g2012", *mode, *files], cwd=work,
                                capture_output=True, text=True, timeout=60)
        if result.returncode or "warning:" in result.stderr.lower():
            raise RuntimeError(f"iverilog: {result.stderr[-1500:]}")
    output = run(["vvp", "sim"], cwd=work)
    return iter(line for line in output.splitlines() if line.startswith("Xumi "))


def compare(work, top, module, sources, rows, trace):
    with (work / "pins.txt").open("w") as data:
        for pins in rows:
            validate(pins, top.data)
            print("".join(f"{pins[k]:0{w}b}" for k, w in top.data.items()), file=data)
    (work / "bench.sv").write_text(bench(top, module, len(rows)))
    views = {"rtl": observe(work, module, [*sources, "bound.v"]),
             "synth": observe(work, module, ["net.v"])}
    for step, frame in enumerate(trace, 1):
        phases = ("before", "after") if top.clock and step > 1 else ("after",)
        for phase in phases:
            expected = frame[phase]
            validate(expected, top.outputs)
            for view, lines in views.items():
                match = re.fullmatch(rf"Xumi {step} {phase} ([01xz]+)", next(lines, ""))
                if not match or len(match[1]) != sum(top.outputs.values()):
                    raise RuntimeError(f"{view}: incomplete output at sample {step} {phase}")
                offset = 0
                for pin, width in top.outputs.items():
                    bits = match[1][offset:offset + width]
                    offset += width
                    actual = bits if "x" in bits or "z" in bits else int(bits, 2)
                    if expected[pin] != actual:
                        return dict(sample=step, phase=phase, signal=pin, view=view,
                                    expected=expected[pin], actual=actual, inputs=rows[step - 1])
    for view, lines in views.items():
        if next(lines, None) is not None:
            raise RuntimeError(f"{view}: extra output samples")
    return None
