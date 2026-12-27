"""A clock-level Verilog bench. Only stimulus, never expected data, is compiled."""
from ..syntax.check import packed
from ..syntax.verify_rtl import run


def prepare(work, design, events, *, clock=None):
    inputs, outputs = design.inputs, design.outputs
    declarations = [f"reg [{w-1}:0] {p};" for p, w in inputs.items()]
    declarations.extend(f"wire [{w-1}:0] {p};" for p, w in outputs.items())
    bindings = ", ".join(f".{p}({p})" for p in inputs | outputs)
    driven = list(inputs)
    edge = ""
    if clock is not None:
        # Settle combinational inputs, then clock in the same time slot
        # before any nonblocking release-stage assignments take effect.
        declarations.append("reg bench_clock;")
        driven[driven.index(clock)] = "bench_clock"
        edge = f" #0 {clock} = bench_clock;"
    (work / "events.bin").write_text("".join(packed(inputs, i)+"\n" for i, _ in events))
    (work / "bench.v").write_text(f"""module tb;
    {' '.join(declarations)}
    {design.top} dut({bindings});
    integer i;
    reg [{sum(inputs.values())-1}:0] levels [0:{len(events)-1}];
    initial begin
        $readmemb("events.bin", levels);
        for (i=0; i<{len(events)}; i=i+1) begin
            {{{', '.join(driven)}}} = levels[i];{edge}
            #1;
            $display("%b", {{{', '.join(outputs)}}});
        end
        $display("PASS");
    end
endmodule
""")


def compare(design, events, trace):
    lines = trace.splitlines()
    if len(lines) != len(events)+1 or lines[-1] != "PASS":
        raise ValueError(f"incomplete RTL simulation: {trace[:160]}")
    for n, (_, expected) in enumerate(events, 1):
        bits = lines[n-1]
        want = packed(design.outputs, expected)
        if bits == want:
            continue
        if len(bits) != len(want):
            raise ValueError(f"{design.name} event {n}: wrong output width")
        offset = 0
        for key, width in design.outputs.items():
            part = slice(offset, offset+width)
            if bits[part] != want[part]:
                if not set(bits[part]) <= {"0", "1"}:
                    raise ValueError(f"{design.name} event {n}: unexpected unknown bits in {key}")
                return n, key, expected[key], int(bits[part], 2)
            offset += width
    return None


def replay(work, design, events, file, fault=None):
    language = "-g2012" if file.endswith(".sv") else "-g2001"
    run(work, "iverilog", language, "-s", "tb", "-o", "bench", file, "bench.v", timeout=90)
    actual = compare(design, events, run(work, "vvp", "bench", timeout=90))
    if actual != fault:
        raise ValueError(f"{design.name} {file}: expected first difference {fault}, got {actual}")
