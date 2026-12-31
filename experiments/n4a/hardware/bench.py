"""Pack the checked transaction trace once, compare both phases inside vvp."""
from pathlib import Path
from time import perf_counter_ns

from xumi_tools.process.vvp import plugins

from ...stage7d.measure import digest
from . import TOP
from .build import tool


def packed(widths, values):
    number = 0
    for name, width in widths.items():
        value = values[name]
        if type(value) is not int or not 0 <= value < (1 << width):
            raise ValueError(f"{name}: expected a known {width}-bit value, got {value!r}")
        number = (number << width) | value
    return number


def bench(inputs, outputs, count, *, top=TOP):
    iwidth, owidth = sum(inputs.values()), sum(outputs.values())
    declarations = []
    for kind, signals in (("reg", inputs), ("wire", outputs)):
        declarations.extend(f"{kind} [{width-1}:0] {name};" for name, width in signals.items())
    bindings = ", ".join(f".{name}({name})" for name in inputs | outputs)
    return f"""module tb;
  reg clk;
  {' '.join(declarations)}
  {top} dut(.clk(clk), {bindings});
  reg [{iwidth+owidth*2-1}:0] samples [0:{count-1}];
  wire [{owidth-1}:0] observed = {{{', '.join(outputs)}}};
  reg [{owidth-1}:0] old_value, new_value;
  integer i;
  initial begin
    $readmemh("trace.hex", samples);
    clk = 0;
    for (i = 0; i < {count}; i = i + 1) begin
      {{{', '.join(inputs)}, old_value, new_value}} = samples[i]; #1;
      if (i != 0 && observed !== old_value) begin
        $display("FAIL %0d before %b %b", i+1, old_value, observed);
        $finish(0);
      end
      clk = 1; #1;
      if (observed !== new_value) begin
        $display("FAIL %0d after %b %b", i+1, new_value, observed);
        $finish(0);
      end
      clk = 0; #1;
    end
    $display("PASS %0d", i);
    $finish(0);
  end
endmodule
"""


def freeze(work: Path, ports, *, top=TOP):
    inputs = {name: w for name, w in ports.inputs.items() if name != "clk"}
    # The second master is tied off. Check all other controls even in idle cycles.
    outputs = {name: w for name, w in ports.outputs.items() if not name.startswith("m1_")}
    count = len(ports.vectors)
    if not count or ports.name != top or ports.vectors[0][0]["rst"] != 1:
        raise ValueError(f"expected {top} starting in reset")
    outbits = sum(outputs.values())
    digits = (sum(inputs.values()) + 2*outbits + 3)//4
    scan = 0
    trace = work / "trace.hex"
    with trace.open("w") as stream:
        for n, (pins, post, pre) in enumerate(ports.vectors):
            if pins.keys() != inputs.keys() or post.keys() != ports.outputs.keys():
                raise ValueError(f"sample {n+1}: wrong pins")
            if n and (not pre or pre.keys() != ports.outputs.keys()):
                raise ValueError(f"sample {n+1}: incomplete before phase")
            if pins["scan"]:
                if not pins["rst"] or pins["scan_addr"] != scan:
                    raise ValueError(f"sample {n+1}: bad reset scan")
                scan += 1
            elif scan or (n and pins["rst"]):
                raise ValueError(f"sample {n+1}: unexpected reset or activity after scan")
            packet = packed(inputs, pins) << (2*outbits)
            if n:
                packet |= packed(outputs, pre) << outbits
            packet |= packed(outputs, post)
            stream.write(f"{packet:0{digits}x}\n")
    tb = work / "tb.v"
    tb.write_text(bench(inputs, outputs, count, top=top))
    result = dict(samples=count, execution=count-scan, scan=scan, phases=2*count-1,
                  observed_bits=outbits, signals=outputs, omitted=sorted(ports.outputs.keys()-outputs.keys()),
                  trace_sha256=digest(trace), bench_sha256=digest(tb))
    return result


def check_log(stdout, outputs, count):
    if stdout.strip() == f"PASS {count}":
        return
    fields = stdout.split()
    if len(fields) == 5 and fields[0] == "FAIL":
        _, sample, phase, expected, actual = fields
        offset = 0
        for name, width in outputs.items():
            want, got = expected[offset:offset+width], actual[offset:offset+width]
            if want != got:
                raise ValueError(f"sample {sample} {phase} {name}: expected {want}, got {got}")
            offset += width
    raise ValueError(f"missing or incomplete replay: {stdout[:300]}")


def replay(folder, file, trace):
    start = perf_counter_ns()
    language = "-g2012" if file.endswith(".sv") else "-g2001"
    tool(folder, "iverilog", language, "-s", "tb", "-o", "sim", file, "tb.v",
         inputs=[file, "tb.v"], outputs=["sim"], timeout=1200)
    built = perf_counter_ns()
    tool(folder, "vvp", "sim", inputs=["sim", "trace.hex", file, "tb.v"], timeout=10800,
         runtime_files=plugins(folder / "sim"), sample_resources=True,
         expected_stdout=f"PASS {trace['samples']}",
         validate=lambda text: check_log(text, trace["signals"], trace["samples"]))
    end = perf_counter_ns()
    return dict(compile_ns=built-start, run_ns=end-built)


def branch(root, target, stage, trace):
    """Isolate executables while sharing the read-only trace between paths."""
    from .build import source
    folder = root / target / stage
    folder.mkdir()
    file = source(target) if stage == "raw" else "netlist.v"
    for name, path in (("trace.hex", root/"trace.hex"), ("tb.v", root/"tb.v"),
                       (file, root/target/file)):
        (folder/name).hardlink_to(path)
    return replay(folder, file, trace)
