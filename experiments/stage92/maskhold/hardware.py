"""Check independent pin samples on raw exports, flattened generic cells and ABC remaps."""
import json
import re
from collections import Counter

from . import TOP, call, check, command, o, require_notice

VIEWS = {"sv": "read_verilog -sv", "v": "read_verilog", "rtlil": "read_rtlil", "gates": "read_rtlil"}
PHASES = ("raw", "generic", "abc")


def bench(work, rows, width):
    def ports(schema):
        return {k: width if n == o.W else n for k, n in schema.items()}

    def word(schema, sample):
        number = 0
        for key, size in schema.items():
            value = sample[key]
            check(type(value) is int and 0 <= value < 1 << size, "bad field "+key)
            number = number << size | value
        return format(number, f"0{(sum(schema.values())+3)//4}x")

    inputs, outputs = ports(o.INPUTS), ports(o.OUTPUTS)
    vectors = [word(inputs, r["inputs"]) for r in rows]
    expected = [word(outputs, r[phase]) for r in rows for phase in ("before", "expect") if phase in r]
    if work is None:
        return expected
    (work/"inputs.hex").write_text("\n".join(vectors)+"\n")
    declarations = "\n".join(f"{kind} [{n-1}:0] {k};" for kind, ports in (
        ("reg", inputs), ("wire", outputs)) for k, n in ports.items())
    names = ", ".join(f".{k}({k})" for k in ["clk", *inputs, *outputs])
    probe = '$display("%h", {' + ", ".join(outputs) + '});'
    text = f"""module tb;
reg clk;
integer cycle;
{declarations}
reg [{sum(inputs.values())-1}:0] vectors[0:{len(rows)-1}];
{TOP} dut({names});
initial begin
    clk = 0;
    $readmemh("inputs.hex", vectors);
    for (cycle = 0; cycle < {len(rows)}; cycle = cycle + 1) begin
        {{{", ".join(inputs)}}} = vectors[cycle];
        #1;
        if (cycle != 0) {probe}
        clk = 1;
        #1;
        {probe}
        clk = 0;
        #1;
    end
end
endmodule
"""
    (work/"bench.v").write_text(text)
    return expected


def play(work, name, expected):
    version = "-g2012" if name.endswith(".sv") else "-g2005"
    build = command(work, ["iverilog", version, "-s", "tb", "-o", "sim", name, "bench.v"])
    check(not build.stderr, build.stderr[:280])
    run = command(work, ["vvp", "sim"])
    check(not run.stderr, run.stderr[:280])
    actual = run.stdout.splitlines()
    check(len(actual) == len(expected), f"{name}: incomplete hardware observations")
    first = next((i for i, (a,b) in enumerate(zip(expected, actual)) if a != b), None)
    result = dict(samples=len(actual), sha256=o.sha(run.stdout.encode()), first=first)
    if first is not None:
        result["actual"] = actual[first]
    return result


def check_fault(report, expected, fault, width):
    n, phase, key, want, got = fault
    index = 2*n - 2 - int(phase == "before")
    ordered = list(o.OUTPUTS)
    offset = sum(width if o.OUTPUTS[k] == o.W else o.OUTPUTS[k]
                 for k in ordered[ordered.index(key)+1:])
    actual = int(expected[index], 16) ^ ((want ^ got) << offset)
    check(report["samples"] == len(expected) and report["first"] == index
          and report["actual"] == format(actual, f"0{len(expected[index])}x"),
          "wrong first corrupt output word")


def cells(path, width, depth):
    mod = json.loads(path.read_bytes())["modules"][TOP]
    mapped = {k:v for k,v in mod["cells"].items() if v["type"] != "$scopeinfo"}
    tally = Counter(c["type"] for c in mapped.values())
    regs = [c for c in mapped.values() if "FF" in c["type"]]
    check(len(regs) == 5*width+12, "extra or missing state")
    enables = mod["ports"]["write_en"]["bits"]
    pins = []
    for slot, wire in enumerate(enables):
        entry = mod["netnames"]["entry"+str(slot)]["bits"]
        bank = [r for r in regs if r["connections"]["Q"][0] in entry]
        check(len(bank) == len(set(entry)) == width and
              {r["connections"]["Q"][0] for r in bank} == set(entry), "missing dictionary state")
        for cell in bank:
            conn = cell["connections"]
            check(cell["type"] == "$_SDFFE_PP0P_" and conn["E"] == [wire]
                  and conn["C"] == mod["ports"]["clk"]["bits"]
                  and conn["R"] == mod["ports"]["rst"]["bits"], "ungated or misrouted entry")
        pins.append(len(bank))
    return dict(types=dict(tally), flops=len(regs), logic=len(mapped)-len(regs), depth=depth,
                write_enable_checks=pins)


def hardware(work, exe, width, style, expected):
    reports = {}
    for view, reader in VIEWS.items():
        name = "design."+view
        emit = command(work, [exe, *call(style, width), "--emit", view, "-o", name])
        require_notice(emit.stderr, width, style)
        script = [f"{reader} {name}", f"hierarchy -check -top {TOP}", "proc", "check -assert"]
        raw = name
        if view in ("rtlil", "gates"):
            raw = "raw.v"
            script.append("write_verilog -noattr raw.v")
        script.extend(["flatten", "opt", f"synth -top {TOP} -flatten -noabc"])
        for phase in PHASES[1:]:
            if phase == "abc":
                script.extend(["abc -g simple", "opt_clean"])
            script.extend(["check -assert", "scc -expect 0", f"write_json {phase}.json", "ltp -noff",
                           f"write_verilog -noattr {phase}.v"])
        run = command(work, ["yosys", "-p", "; ".join(script)])
        check(not run.stderr, run.stderr[:260])
        depths = re.findall(r"Longest topological path in PatchDirectory \(length=(\d+)\)", run.stdout)
        check(len(depths) == 2, "incomplete path calculation")
        costs = {phase: cells(work/(phase+".json"), width, int(depth))
                 for phase, depth in zip(PHASES[1:], depths, strict=True)}
        traces = {phase: play(work, raw if phase=="raw" else phase+".v", expected) for phase in PHASES}
        check(all(v["first"] is None for v in traces.values()), (view, style, traces))
        reports[view] = dict(output=o.sha((work/name).read_bytes()), cost=costs, traces=traces)
    return reports
