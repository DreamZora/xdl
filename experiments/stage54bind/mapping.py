"""Project-specific physical checks on actual Yosys cells and top-level bits."""
from collections import Counter
from itertools import product
import json

from . import require, run, simulate


def extract(top, lanes, direct):
    ports = {k: p["bits"][0] for k, p in top["ports"].items() if len(p["bits"]) == 1}
    cells = {k: c for k, c in top["cells"].items() if c["type"] != "$scopeinfo"}
    counts = Counter(c["type"] for c in cells.values())
    require(counts["SB_DFFESR"] == 2 and counts.keys() == {"SB_DFFESR", "SB_CARRY", "SB_LUT4"},
            f"unexpected cells {counts}")
    enable = {cells[f"{lane}.stage.physical"]["connections"]["E"][0] for lane in lanes}
    relevant = {}
    for name, cell in cells.items():
        pins = {k: wire[0] for k, wire in cell["connections"].items()}
        if name.endswith(".physical") or (cell["type"] == "SB_LUT4" and pins["O"] in enable):
            require(all(len(wire) == 1 for wire in cell["connections"].values()), name)
            relevant[name] = dict(kind=cell["type"], pins=pins)
            if cell["type"] == "SB_LUT4":
                relevant[name]["init"] = int(cell["parameters"]["LUT_INIT"], 2)
    facts = dict(ports=ports, counts=dict(counts), cells=relevant)
    check(facts, lanes, direct)
    return facts


def check(facts, lanes, direct):
    p, cells = facts["ports"], facts["cells"]
    require(len(cells) == (3 if direct else 5) and len(set(p.values())) == len(p), "physical cone size")

    def lut(name, first, second, truth):
        cell = cells[name]
        require(cell["kind"] == "SB_LUT4", f"expected LUT for {name}")
        pins = cell["pins"]
        observed = []
        for a, b in product((0, 1), repeat=2):
            values = {"0": 0, "1": 1, p[first]: a, p[second]: b}
            index = sum(values[pins[f"I{i}"]] << i for i in range(4))
            observed.append(cell["init"] >> index & 1)
        require(observed == truth, f"{name}: wrong LUT truth table {observed}")

    for side, lane in zip("lr", lanes):
        name = f"{lane}.stage.physical"
        reg = cells[name]
        enable = reg["pins"]["E"]
        require(reg["kind"] == "SB_DFFESR" and reg["pins"] == dict(
            C=p["clk"], R=p["rst"], E=enable, D=p["d_"+side], Q=p["q_"+side]), f"{name}: wrong pins")
        if direct:
            require(enable == p["en_"+side], f"{name}: expected direct E")
        else:
            drivers = [k for k, c in cells.items() if c["pins"].get("O") == enable]
            require(len(drivers) == 1, f"{name}: ambiguous enable drive")
            lut(drivers[0], "rst", "en_"+side, [0, 1, 1, 1])
    require(cells["choose.physical"]["pins"]["O"] == p["grant"], "grant output")
    lut("choose.physical", "q_l", "q_r", [0, 0, 1, 0])


def synth(work, top, lanes, model, *, direct=False):
    command = (f"read_verilog bound.v; synth_ice40 -top {top} -noabc -noabc9 "
               "-json cells.json; write_verilog -noattr mapped.v")
    run("yosys", "-q", "-p", command, cwd=work)
    net = json.loads((work/"cells.json").read_bytes())["modules"][top]
    return dict(net=extract(net, lanes, direct),
                mapped=simulate(work, top, "mapped.v", model, direct=direct))
