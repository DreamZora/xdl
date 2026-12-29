"""Replay each distinct output against independent expected bits."""
import json
import subprocess

from .layout import same

FORMATS = ("v", "sv", "rtlil", "gates")


def harness(root, suite, width, rows):
    pipe = suite == "pipe"
    if pipe:
        top = "Top"
        inputs = {"rst": 1, "src_valid": 1, "src_data": width, "dst_ready": 1}
        outputs = {"src_ready": 1, "dst_data": width, "dst_valid": 1, "mirror_data": width + 1}
    else:
        top = "Monitor"
        inputs = dict.fromkeys(("sample", "addr", "lo", "hi"), width)
        outputs = {"alarm": 1, "hit": 1, "offset": width}

    def bits(fields, data):
        same(set(data), set(fields), "public ports")
        return "".join(format(data[k], f"0{w}b") for k, w in fields.items())

    nout = sum(outputs.values())
    total = sum(inputs.values()) + nout * (2 if pipe else 1)
    with (root / "vectors.mem").open("w") as stream:
        for row in rows:
            before = bits(outputs, row["before"]) if "before" in row else "0" * nout
            line = bits(inputs, row["inputs"]) + (before if pipe else "") + bits(outputs, row["expect"])
            same(len(line), total, "vector width")
            print(line, file=stream)
    ports = [*inputs, *outputs, *(["clk"] if pipe else [])]
    declarations = "\n".join(f"{kind} [{w-1}:0] {name};"
                              for kind, fields in [("reg", inputs), ("wire", outputs)]
                              for name, w in fields.items())
    wires = ", ".join(f".{name}({name})" for name in ports)
    fields = ", ".join([*inputs] + (["pre"] if pipe else []) + ["post"])
    sample = "{" + ", ".join(outputs) + "}"
    edge = ""
    if pipe:
        edge = f"""
            if (i != 0 && {sample} !== pre) $fatal(1, "before %0d", i+1);
            clk=1; #1;"""
    (root / "tb.sv").write_text(f"""module tb;
    {declarations}
    reg clk=0;
    integer i;
    reg [{nout-1}:0] pre, post;
    reg [{total-1}:0] vectors[0:{len(rows)-1}];
    {top} dut({wires});
    initial begin
        $readmemb("vectors.mem", vectors);
        for (i=0; i<{len(rows)}; i=i+1) begin
            {{{fields}}}=vectors[i]; #1;{edge}
            if ({sample} !== post) $fatal(1, "after %0d", i+1);
            clk=0; #1;
        end
        $display("checked %0d", i);
    end
endmodule
""")
    return top


def hardware(root, suite, params, rows, artifacts):
    def run(*args):
        p = subprocess.run(args, cwd=root, capture_output=True, timeout=45, text=True)
        if p.returncode:
            raise ValueError(f"{args}: {p.stdout[-400:]} {p.stderr[-600:]}")
        return p.stdout

    top = harness(root, suite, params["W"], rows)
    for fmt in FORMATS:
        file = "dut." + fmt
        (root / file).write_text(artifacts[fmt])
        if fmt in ("rtlil", "gates"):
            run("yosys", "-q", "-p", f"read_rtlil {file}; hierarchy -check -top {top}; "
                                     "proc; opt; write_verilog -noattr converted.v")
            file = "converted.v"
        run("iverilog", "-g2012", "-s", "tb", "-o", "sim", file, "tb.sv")
        same(run("vvp", "sim").strip(), f"checked {len(rows)}", fmt)
    run("yosys", "-q", "-p", f"read_verilog dut.v; synth -top {top} -flatten -noabc; "
                              "write_json mapped.json")
    cells = json.loads((root / "mapped.json").read_text())["modules"][top]["cells"].values()
    kinds = [cell["type"] for cell in cells if cell["type"] != "$scopeinfo"]
    return dict(rows=len(rows), formats=list(FORMATS), generic_cells=len(kinds),
                flip_flops=sum("DFF" in k for k in kinds))
