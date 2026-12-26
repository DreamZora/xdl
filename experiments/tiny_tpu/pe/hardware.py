"""Check both RTL dialects and both direct netlists, before and after synthesis."""
from hashlib import sha256
import json

from ...stage7a.runner import check_hierarchy, check_ports, invoke, success
from ...stage8a.small import check_cells
from ...syntax.verify_rtl import check_language, run, write_dut, yosys_read
from .oracle import INPUTS, OUTPUTS

PAIRS = {"PeRow": ("left", "right"), "PeColumn": ("upper", "lower")}
TARGETS = ("sv", "v", "rtlil", "gates")


def stimulus(top, rows):
    if not rows or rows[0]["inputs"]["clk"] or rows[0]["inputs"]["rst_n"]:
        raise ValueError("the first event must assert reset with the clock low")
    lines = []
    for row in rows:
        pins = row["inputs"]
        if pins.keys() != INPUTS[top].keys() or row["expect"].keys() != OUTPUTS[top].keys():
            raise ValueError(f"{top}: missing or extra pins")
        bits = ""
        for key, width in INPUTS[top].items():
            if not 0 <= pins[key] < 1 << width:
                raise ValueError(f"{key} outside {width}-bit range")
            bits += f"{pins[key]:0{width}b}"
        lines.append(bits)
    return "\n".join(lines) + "\n"


def bench(top, count):
    # Start out of reset so the first assertion is visible even to gate models.
    # Settle data before changing the clock, and sample only after NBA updates.
    inputs, outputs = INPUTS[top], OUTPUTS[top]
    declarations = ["module tb;", "logic clk = 0, rst_n = 1, next_clk, next_rst_n;"]
    for pin, width in inputs.items():
        if pin not in ("clk", "rst_n"):
            declarations.append(f"logic [{width-1}:0] {pin};")
    for pin, width in outputs.items():
        declarations.append(f"wire [{width-1}:0] {pin};")
    drive = ", ".join(f"next_{p}" if p in ("clk", "rst_n") else p for p in inputs)
    return "\n".join(declarations) + f"""
{top} dut(.*);
logic [{sum(inputs.values())-1}:0] stimulus [0:{count-1}];
integer i;
initial begin
    $readmemb("stimulus.mem", stimulus);
    #1;
    for (i = 0; i < {count}; i = i + 1) begin
        {{{drive}}} = stimulus[i];
        #1; {{clk, rst_n}} = {{next_clk, next_rst_n}};
        #1; $display("%0d %b", i+1, {{{', '.join(outputs)}}});
    end
    $display("DONE");
end
endmodule
"""


def verify_trace(top, rows, trace, fault=None):
    outputs = OUTPUTS[top]
    lines = trace.splitlines()
    if len(lines) != len(rows) + 1 or lines[-1] != "DONE":
        raise ValueError(f"{top}: incomplete or extra observations")
    first = None
    for i, row in enumerate(rows, 1):
        label, _, bits = lines[i-1].partition(" ")
        if label != str(i) or len(bits) != sum(outputs.values()) or set(bits) - {"0", "1"}:
            raise ValueError(f"{top} event {i}: invalid observation {lines[i-1]!r}")
        for signal, width in outputs.items():
            want = row["expect"][signal]
            actual, bits = int(bits[:width], 2), bits[width:]
            if actual != want and first is None:
                first = (i, signal, want, actual)
    if first != fault:
        raise ValueError(f"{top}: expected first difference {fault}, got {first}")
    result = dict(events=len(rows), trace_sha256=sha256(trace.encode()).hexdigest())
    if first:
        result["first_difference"] = first
    return result


def check_pair(top, module, fault):
    # Neither the row nor the column feeds both registered outputs to its neighbour.
    for index, instance in enumerate(PAIRS[top]):
        pins = module["cells"][instance]["connections"]
        expected = dict(clk="clk", rst_n="rst_n")
        if not fault:
            expected.update({p: p + str(index) for p in OUTPUTS["Pe"]})
            if top == "PeRow":
                expected.update(load_weight=f"load{index}", weight_in="weight_in",
                                act_in="act_out0" if index else "act_in", psum_in=f"psum{index}")
            else:
                expected.update(load_weight="load_weight", weight_in=f"weight{index}",
                                act_in=f"act{index}", psum_in="psum_out0" if index else "psum_in")
        for pin, actual in expected.items():
            if pins[pin] != module["ports"][actual]["bits"]:
                raise ValueError(f"{top}.{instance}.{pin} must connect to {actual}")


def structure(top, modules, raw_target=None, fault=None):
    graph = {"Pe": {"mul": "Mul8"}, "Mul8": {}}
    if top in PAIRS:
        graph[top] = dict.fromkeys(PAIRS[top], "Pe")
    check_hierarchy(modules, graph, netlist=True)
    check_ports(modules["Pe"], INPUTS["Pe"], OUTPUTS["Pe"])
    if top in PAIRS:
        check_ports(modules[top], INPUTS[top], OUTPUTS[top])
        check_pair(top, modules[top], fault)
    state, logic, widths = [], [], []
    ports = modules["Pe"]["ports"]
    for name, module in modules.items():
        for cell in module["cells"].values():
            kind = cell["type"]
            if kind in modules:
                continue
            pins = cell["connections"]
            if raw_target == "gates" and any(len(bits) != 1 for bits in pins.values()):
                raise ValueError(f"{name}: multi-bit gate pin")
            if "Q" not in pins:
                logic.append(kind)
                continue
            if ((raw_target == "rtlil" and kind != "$adff")
                    or (raw_target == "gates" and kind != "$_DFF_PN0_")):
                raise ValueError(f"{name}: wrong register type {kind} for {raw_target}")
            widths.append(len(pins["Q"]))
            if kind == "$adff":
                params = cell["parameters"]
                valid = (int(params["CLK_POLARITY"], 2), int(params["ARST_POLARITY"], 2),
                         int(params["ARST_VALUE"], 2)) == (1, 0, 0)
                clk, rst = "CLK", "ARST"
            else:
                valid = kind in ("$_DFF_PN0_", "$_DFFE_PN0P_")
                clk, rst = "C", "R"
            if (name != "Pe" or not valid or pins[clk] != ports["clk"]["bits"]
                    or pins[rst] != ports["rst_n"]["bits"]):
                raise ValueError(f"{name}: unexpected register or clock/reset wiring {cell}")
            state.extend(pins["Q"])
    expected = [bit for p in OUTPUTS["Pe"] for bit in ports[p]["bits"]]
    if len(set(state)) != 48 or sorted(state) != sorted(expected):
        raise ValueError("Pe: expected 48 independent state bits driving the three outputs")
    if raw_target == "rtlil" and sorted(widths) != [8, 8, 32]:
        raise ValueError("Pe: expected three word-level registers")
    if raw_target in ("rtlil", "gates"):
        check_cells(raw_target, logic)
    # Expand both calls, excluding the instance wrappers from primitive counts.
    copies = 1 if top == "Pe" else 2
    cells = sum((len(m["cells"]) - len(graph[name])) * (1 if name == top else copies)
                for name, m in modules.items())
    return dict(state_bits=copies * len(state), primitive_cells=cells)


def run_hardware(work, command, top, rows, fault=None):
    (work / "stimulus.mem").write_text(stimulus(top, rows))
    (work / "tb.sv").write_text(bench(top, len(rows)))
    report = {}
    for target in TARGETS:
        text = success(invoke(work, command, "--emit", target))
        payload = text.encode()
        stats = report[target] = dict(sha256=sha256(payload).hexdigest(), bytes=len(payload))
        if target in ("sv", "v"):
            write_dut(work, text, target)
            read, raw = yosys_read(target), f"dut.{target}"
        else:
            (work / "dut.il").write_bytes(payload)
            read, raw = "read_rtlil dut.il", "raw.v"
        run(work, "yosys", "-q", "-p",
            f"{read}; hierarchy -check -top {top}; proc; check -assert; "
            "write_json raw.json; write_verilog -noattr raw.v; "
            f"synth -top {top} -noabc; check -assert; "
            "write_json mapped.json; write_verilog -noattr mapped.v")
        for phase, file in (("raw", raw), ("mapped", "mapped.v")):
            modules = json.loads((work / f"{phase}.json").read_text())["modules"]
            cost = structure(top, modules, target if phase == "raw" else None, fault)
            if file == f"{phase}.v":
                check_language(work, "v", phase)
            run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", file, "tb.sv")
            trace = run(work, "vvp", "sim", timeout=120)
            stats[phase] = cost | verify_trace(top, rows, trace, fault)
    return report
