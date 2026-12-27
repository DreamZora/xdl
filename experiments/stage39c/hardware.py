"""Check settled pins in each language and independent iCE40 mappings."""
from hashlib import sha256
import json

from ..stage33b.__main__ import run, digest
from . import require
from .paths import paths

READ = dict(sv="read_verilog -sv source", v="read_verilog source", rtlil="read_rtlil source")


def bench(d):
    def wires(keyword, pins):
        return "\n".join(f"    {keyword} [{w-1}:0] {pin};" for pin, w in pins.items())

    inputs = ", ".join(d.inputs)
    outputs = ", ".join(d.outputs)
    pins = ", ".join(f".{name}({name})" for name in d.inputs | d.outputs)
    return f"""module tb;
    reg clk = 0;
{wires('reg', d.inputs)}
{wires('wire', d.outputs)}
    {d.top} dut(.clk(clk), {pins});
    integer fd, n = 0;
    reg [{sum(d.inputs.values())-1}:0] stimulus;
    initial begin
        fd = $fopen("pins.txt", "r");
        if (!fd) $fatal(1, "missing input");
        while ($fscanf(fd, "%b", stimulus) == 1) begin
            {{{inputs}}} = stimulus;
            #1;
            if (n) $display("before %b", {{{outputs}}});
            clk = 1;
            #1;
            $display("after %b", {{{outputs}}});
            clk = 0;
            #1;
            n = n + 1;
        end
        $fclose(fd);
    end
endmodule
"""


def pack(ports, row):
    return "".join(f"{row[k]:0{w}b}" for k, w in ports.items())


def expected(design, rows):
    result = []
    for row in rows:
        if "before" in row:
            result.append("before "+pack(design.outputs, row["before"]))
        result.append("after "+pack(design.outputs, row["expect"]))
    return result


def check(design, rows, text):
    reference = expected(design, rows)
    for n, (want, actual) in enumerate(zip(reference, text.splitlines(), strict=True)):
        require(want == actual, f"{design.top} sample {(n+1)//2+1}: {want} != {actual}")
    return sha256(text.encode()).hexdigest()


def simulate(work, design, rows, model, file):
    label = "mapped" if model else "raw"
    library = ["-DNO_ICE40_DEFAULT_ASSIGNMENTS", model] if model else []
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", label, *library, file, "tb.sv",
        log=label+".warnings")
    require(not (work/(label+".warnings")).read_bytes(), "unexpected Icarus warning")
    text = run(work, "vvp", label)
    (work/(label+".log")).write_text(text)
    return check(design, rows, text)


def evaluate(work, design, key, text, traces, model):
    old, fmt, sha = key
    work.mkdir()
    (work/"source").write_text(text)
    require(digest(work/"source") == sha, "wrong input snapshot")
    rows = traces[old]
    (work/"pins.txt").write_text("".join(pack(design.inputs, r["inputs"])+"\n" for r in rows))
    (work/"tb.sv").write_text(bench(design))
    raw = "source"
    if fmt == "rtlil":
        run(work, "yosys", "-qp", "read_rtlil source; write_verilog -noattr raw.v")
        raw = "raw.v"
    run(work, "iverilog", "-g2012" if fmt == "sv" else "-g2001", "-tnull", raw)
    original = simulate(work, design, rows, None, raw)
    script = (READ[fmt] + f"; synth_ice40 -device hx -top {design.top} -json mapped.json; "
              "check -assert; write_verilog -noattr mapped.v")
    (work/"map.ys").write_text(script+"\n")
    (work/"map.log").write_text(run(work, "yosys", "-s", "map.ys", log="map.warnings"))
    module = json.loads((work/"mapped.json").read_bytes())["modules"][design.top]
    resources = paths(module, design, old)
    mapped = simulate(work, design, rows, model, "mapped.v")
    require(mapped == original, "mapped trace differs")
    return dict(mode="old" if old else "new", fmt=fmt, source=sha,
                mapped=digest(work/"mapped.v"), script=digest(work/"map.ys"),
                trace=mapped, observations=2*len(rows)-1, **resources)
