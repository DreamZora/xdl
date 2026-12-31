"""Pin-for-pin replay via Icarus, with a fixed trace and simultaneous active edges."""
from pathlib import Path
from time import perf_counter

from ..stage94.check import run, simulate
from .oracle import ports, trace


ROOT = Path(__file__).resolve().parent
LANGS = ("xumi", "chisel", "spinal", "veryl")


def bench(work, upgrade, rows, *, tag_bits=6):
    ins, outs = ports(upgrade)
    if upgrade:
        ins["a_tag"] = ins["b_tag"] = outs["tag"] = tag_bits
    width = sum(ins.values()) + 2 * sum(outs.values())
    with (work / "stim.hex").open("w") as stream:
        for step in rows:
            value = 0
            for values, group in zip(step, (ins, outs, outs)):
                for name, bits in group.items():
                    assert 0 <= values[name] < 1 << bits
                    value = value << bits | values[name]
            print(f"{value:x}", file=stream)
    tb = ["module testbench;", "integer i;",
          f"reg [{width-1}:0] steps [0:{len(rows)-1}];"]
    for group, kind in ((ins, "reg"), (outs, "wire")):
        tb.extend(f"{kind} [{bits-1}:0] {name};" for name, bits in group.items())
    tb.append("reg pulse_src, pulse_dst;")
    fields = ["pulse_src", "pulse_dst", *list(ins)[2:]]
    for phase in ("pre", "post"):
        for name, bits in outs.items():
            tb.append(f"reg [{bits-1}:0] {phase}_{name};")
            fields.append(phase + "_" + name)
    tb += ["Trial uut(" + ", ".join(f".{k}({k})" for k in (*ins, *outs)) + ");",
           "initial begin", '$readmemh("stim.hex", steps);',
           "clk_src = 0; clk_dst = 0; rst_n = 1; #2;",
           f"for (i=0; i<{len(rows)}; i=i+1) begin",
           "{" + ", ".join(fields) + "} = steps[i]; #2;"]
    for phase in ("pre", "post"):
        for name in outs:
            tb.append(f'if ({name} !== {phase}_{name}) '
                      f'$fatal(1, "Trial step=%0d {phase}.{name} expected=%h actual=%h", '
                      f'i, {phase}_{name}, {name});')
        if phase == "pre":
            tb.append("{clk_src, clk_dst} <= {pulse_src, pulse_dst}; #2;")
    tb += ["clk_src = 0; clk_dst = 0; #2;", "end",
           f'$display("PASS Trial {len(rows)}");', "$finish;", "end", "endmodule"]
    (work / "tb.sv").write_text("\n".join(tb) + "\n")


def public(language, output):
    output.mkdir(parents=True)
    begin = perf_counter()
    try:
        run(".", "sh", ROOT / "build.sh", language, ROOT / language / "after", output)
        run(output, "iverilog", "-g2012", "-s", "Trial", "-tnull", "Trial.sv")
        rows, _ = trace(True, False)
        bench(output, True, rows)
        simulate(output, "Trial.sv", "Trial", len(rows))
        print(f"PASS Trial {len(rows)}")
    finally:
        print(f"wait {perf_counter() - begin:.3f} s", flush=True)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("language", choices=LANGS)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    public(args.language, args.output)
