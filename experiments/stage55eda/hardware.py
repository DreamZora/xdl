"""Check the chosen leaf in the physical netlist and all logical observations."""
from collections import Counter
import json
import shutil

from . import bank, loom, xc7
from ..stage54bind import require, run
from ..stage54bind.mapping import extract


def parse(work, rtl, top):
    # Parse the design file before introducing any testbench or library.
    # Physical leaves are external at this point, then required in all replays.
    mode = "-g2001" if rtl.suffix == ".v" else "-g2012"
    run("iverilog", mode, "-tnull", "-i", "-s", top, rtl, cwd=work)


def replay(case, work, rtl, *, logical=False, mapped=False):
    models = () if logical or (mapped and case.device in {"lab", "loom4"}) else case.models
    fault = "" if logical else case.fault
    if case.top.stem == "Bank":
        return bank.simulate(work, "Bank", rtl, *models, direct=fault == "direct")
    if case.top.stem == "Braid":
        observed = loom.replay(work, rtl, *models)
        expected = []
        if fault == "crossed":
            expected = [dict(loom.inputs(i), expected=value, actual=loom.ANSWERS[i ^ 256])
                        for i, value in enumerate(loom.ANSWERS) if loom.inputs(i)["a"] != loom.inputs(i)["b"]]
        require(observed == expected, (rtl, observed[:1]))
        return dict(samples=512, mismatches=len(observed), first=observed[:1])
    trace = xc7.scan(work, rtl, *models)
    require(trace == xc7.TRUTH, (rtl, trace))
    return dict(samples=64, mismatches=0)


def check_local(modules):
    def check(parent, name, wires):
        module = modules[parent]
        cell = module["cells"][name]
        expected = {k: module["ports"][v]["bits"] for k, v in wires.items()}
        require(cell["connections"] == expected, (parent, name, cell))
        return cell["type"]

    for side, lane in zip("lr", ("left", "right")):
        mid = check("Bank", lane, dict(clk="clk", rst="rst", enable="en_"+side, data="d_"+side, q="q_"+side))
        leaf = check(mid, "stage", {k: k for k in ("clk", "rst", "enable", "data", "q")})
        reg = check(leaf, "physical", dict(CK="clk", CLR="rst", EN="enable", D="data", Q="q"))
        require(reg == "LabReg", reg)
    gate = modules["Bank"]["cells"]["choose"]
    ports = modules["Bank"]["ports"]
    require(gate["connections"] == dict(flags=ports["q_r"]["bits"] + ports["q_l"]["bits"],
                                        y=ports["grant"]["bits"]), gate)
    block = check(gate["type"], "physical", dict(F="flags", Y="y"))
    require(block == "LabGate", block)
    return {k: Counter(c["type"] for c in modules[k]["cells"].values()) for k in (reg, block)}


def check_xc7(top, double):
    cell, = top["cells"].values()
    require(cell["type"] == "LUT6" and cell["parameters"]["INIT"] == xc7.TRUTH[::-1], cell)
    ports = top["ports"]
    data = ports["flags"]["bits"] + ports["index"]["bits"]
    output = ports["active"]["bits"]
    require(len(set(data + output)) == 7 and all(type(bit) is int for bit in data + output), ports)
    order = (0, 2, 1, 3, 5, 4) if double else tuple(range(6))
    expected = {f"I{i}": [data[source]] for i, source in enumerate(order)}
    require(cell["connections"] == dict(expected, O=output), cell)
    return dict(cell=cell["type"], init=cell["parameters"]["INIT"],
                pins=[xc7.PINS[i] for i in order], misplaced=[i for i, n in enumerate(order) if i != n])


def physical(case, work, rtl):
    parse(work, rtl, case.top.stem)
    before = replay(case, work, rtl)
    dialect = "-sv " if rtl.suffix == ".sv" else ""
    commands = [f"read_verilog {dialect}{rtl.name}"]
    if case.device == "ice40":
        commands.append("synth_ice40 -top Bank -noabc -noabc9")
    elif case.device == "xc7":
        commands.append("synth_xilinx -top StatusMux -family xc7 -flatten -noiopad")
    else:
        for model in case.models:
            shutil.copyfile(model, work / model.name)
            commands.append("read_verilog " + model.name)
        commands.append("synth -top " + case.top.stem)
    commands.extend(["check -assert", "write_verilog -noattr netlist.v"])
    if case.device == "xc7":
        commands.extend(["select StatusMux", "write_json -selected -noscopeinfo netlist.json"])
    else:
        commands.append("write_json netlist.json")
    run("yosys", "-q", "-p", "; ".join(commands), cwd=work)
    modules = json.loads((work / "netlist.json").read_bytes())["modules"]
    if case.device == "ice40":
        pins = extract(modules["Bank"], ("left", "right"), case.fault == "direct")["counts"]
    elif case.device == "xc7":
        pins = check_xc7(modules["StatusMux"], case.fault == "double")
    elif case.device == "loom4":
        pins = loom.inspect_netlist(work, case.fault == "crossed")
    else:
        pins = check_local(modules)
    after = replay(case, work, work / "netlist.v", mapped=True)
    require(before == after, (rtl, before, after))
    return dict(pins=pins, rtl=before, netlist=after)
