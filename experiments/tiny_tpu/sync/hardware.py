"""Check synchronous storage and compare all observations after the first edge."""
from hashlib import sha256
import json

from ...stage7a.runner import check_hierarchy, check_ports, invoke, success
from ...stage8a.small import check_cells
from ...syntax.verify_rtl import check_language, run, write_dut, yosys_read
from ..full.hardware import CHILDREN, PORTS, TOP, WIDTHS, check_array, check_top
from ..full.oracle import OUTPUTS
from ..replay import TARGETS, verify_trace
from .oracle import INPUTS


def reset_value(module, cell, target):
    """Read the immediate reset mux on RTL DFFs or the raw reset pin on direct cells."""
    p, kind, pars = cell["connections"], cell["type"], cell["parameters"]
    clk, rst = (module["ports"][name]["bits"] for name in ("clk", "rst"))
    if target == "gates":
        if kind in ("$_SDFF_PP0_", "$_SDFF_PP1_") and p["C"] == clk and p["R"] == rst:
            return int(kind == "$_SDFF_PP1_")
    elif p.get("CLK") == clk and pars.get("CLK_POLARITY") == "1":
        if target == "rtlil":
            if kind == "$sdff" and p["SRST"] == rst and pars["SRST_POLARITY"] == "1":
                return int(pars["SRST_VALUE"], 2)
        elif kind == "$dff":
            for mux in module["cells"].values():
                pins = mux["connections"]
                if mux["type"] == "$mux" and pins["Y"] == p["D"] and pins["S"] == rst:
                    return int("".join(reversed(pins["B"])), 2)
    raise ValueError(f"{target}: unexpected reset or clock for {kind}")


def n2_names(module):
    """Reuse N2's wiring checks. Only port labels change, not the nets."""
    cells = {}
    for name, cell in module["cells"].items():
        pins = cell["connections"]
        if "rst" in pins:
            cell = dict(cell, connections=dict(pins, rst_n=pins["rst"]))
        cells[name] = cell
    ports = module["ports"]
    return dict(module, ports=dict(ports, rst_n=ports["rst"]), cells=cells)


def structure(modules, target):
    check_hierarchy(modules, CHILDREN, netlist=True)
    state_bits = cells = 0
    for name, module in modules.items():
        inputs, outputs = PORTS[name]
        check_ports(module, {("rst" if k == "rst_n" else k): v for k, v in inputs.items()}, outputs)
        children = CHILDREN[name]
        pins = module["ports"]
        for child, module_type in children.items():
            if module_type != "Mul8":
                conns = module["cells"][child]["connections"]
                for control in ("clk", "rst"):
                    if conns[control] != pins[control]["bits"]:
                        raise ValueError(f"{name}.{child}: incorrect {control}")
        local = [c for c in module["cells"].values() if c["type"] not in modules]
        if target in ("rtlil", "gates"):
            # Yosys proc folds equality to zero into one-bit logic_not.
            check_cells(target, (c["type"] for c in local if not (
                target == "rtlil" and c["type"] == "$logic_not" and len(c["connections"]["Y"]) == 1)))
        bits = {}
        for cell in local:
            conns = cell["connections"]
            if target == "gates" and any(len(v) != 1 for v in conns.values()):
                raise ValueError(f"{name}: multi-bit gate pin")
            if "Q" not in conns:
                continue
            if target:
                value = reset_value(module, cell, target)
            else:
                # Synthesis may absorb local counter clear into the synchronous reset.
                if (cell["type"] not in {"$_SDFF_PP0_", "$_SDFFE_PP0P_", "$_SDFFE_PP0N_",
                                         "$_SDFFE_PP1P_", "$_SDFF_PP1_"}
                        or conns["C"] != pins["clk"]["bits"]):
                    raise ValueError(f"{name}: unexpected mapped clock or state")
                value = int("PP1" in cell["type"])
            for i, bit in enumerate(conns["Q"]):
                if type(bit) is not int or bit in bits:
                    raise ValueError(f"{name}: shared or invalid state output")
                bits[bit] = (value >> i) & 1
        expected = sum(WIDTHS.get(name, []))
        if name == "Controller4" and not target and pins["fsm_state"]["bits"][2] == "0":
            expected -= 1
        if len(bits) != expected:
            raise ValueError(f"{name}: {len(bits)} state bits, expected {expected}")
        if name == "Array4":
            if [bits[b] for b in module["netnames"]["load_col_oh"]["bits"]] != [1, 0, 0, 0]:
                raise ValueError("incorrect first weight column")
        elif any(bits.values()):
            raise ValueError(f"{name}: expected reset to zero")
        copies = 16 if name in ("Pe", "Mul8") else 1
        state_bits += copies * len(bits)
        cells += copies * len(local)
    check_array(n2_names(modules["Array4"]))
    check_top(n2_names(modules[TOP]))
    return dict(primitive_cells=cells, state_bits=state_bits)


def prepare(work, rows):
    if rows[0]["inputs"] != dict(clk=0, rst=1, start=0, a_in=0, b_in=0):
        raise ValueError("the first low event must precede synchronous reset")
    lines = []
    for row in rows:
        pins = row["inputs"]
        if pins.keys() != INPUTS.keys() or row["expect"].keys() != OUTPUTS.keys():
            raise ValueError("unexpected port set")
        if any(not 0 <= pins[k] < 1 << w for k, w in INPUTS.items()):
            raise ValueError("value outside port width")
        lines.append("".join(f"{pins[k]:0{w}b}" for k, w in INPUTS.items()))
    (work / "stimulus.mem").write_text("\n".join(lines) + "\n")
    outputs = "\n".join(f"wire [{w-1}:0] {p};" for p, w in OUTPUTS.items())
    (work / "tb.sv").write_text(f"""module tb;
logic clk = 0, next_clk, rst, start;
logic [127:0] a_in, b_in;
{outputs}
TinyTpu dut(.*);
logic [{sum(INPUTS.values())-1}:0] stimulus [0:{len(rows)-1}];
integer i;
initial begin
    $readmemb("stimulus.mem", stimulus);
    for (i = 0; i < {len(rows)}; i = i + 1) begin
        {{next_clk, rst, start, a_in, b_in}} = stimulus[i];
        #1; clk = next_clk;
        #1; if (i > 0) $display("%0d %b", i, {{{', '.join(OUTPUTS)}}});
    end
    $display("DONE");
end
endmodule
""")


def hardware(work, command, rows, target):
    """Each target is first parsed alone. No synthesis is needed for Xumi export."""
    if target not in TARGETS:
        raise ValueError(target)
    prepare(work, rows)
    text = success(invoke(work, command, "--emit", target))
    if target in ("sv", "v"):
        write_dut(work, text, target)
        read, raw = yosys_read(target), f"dut.{target}"
    else:
        (work / "dut.il").write_text(text)
        read, raw = "read_rtlil dut.il", "raw.v"
    result = dict(bytes=len(text.encode()), sha256=sha256(text.encode()).hexdigest())
    run(work, "yosys", "-q", "-p",
        f"{read}; hierarchy -check -top TinyTpu; proc; check -assert; "
        "write_json raw.json; write_verilog -noattr raw.v; "
        "synth -top TinyTpu -noabc; check -assert; "
        "write_json mapped.json; write_verilog -noattr mapped.v", timeout=120)
    for phase, file in (("raw", raw), ("mapped", "mapped.v")):
        modules = json.loads((work / f"{phase}.json").read_text())["modules"]
        cost = structure(modules, target if phase == "raw" else None)
        if file == f"{phase}.v":
            check_language(work, "v", phase)
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", file, "tb.sv", timeout=120)
        output = run(work, "vvp", "sim", timeout=120)
        result[phase] = cost | verify_trace(TOP, rows[1:], output, OUTPUTS)
    return result
