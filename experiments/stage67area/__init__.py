"""Fixture-only classification. Never alter the mapped Verilog or SDC ports."""
from copy import deepcopy
from pathlib import Path

from extensions.ihp.sg13g2.engine.dual import inventory
from ..stage57sta.reference import require

HERE = Path("experiments/stage67area")
SOURCE = Path("examples/stage67/Recovery.xum")
TOP = "Recovery"
TX = ("request", "confirmed", "xumi$confirmed$meta", "issued")
RX = ("answer", "visible", "xumi$visible$meta", "prepared", "committed", "unknown_result", "effects")
CROSS = {("answer", "xumi$confirmed$meta"), ("request", "xumi$visible$meta")}
COUNTERS = {"issued": "serial", "effects": "total"}


def width(name):
    return 3 if name in COUNTERS else 1


def zero(graph, index):
    # Follow only single-bit wire aliases, never simplify conditionals here.
    seen = set()
    while index not in seen:
        seen.add(index)
        node = graph["nodes"][index]
        if node["op"] == "const":
            return node["value"] == 0 and node["width"] == 1
        if node["op"] != "ref":
            return False
        signal = graph["signals"][node["signal"]]
        if signal["role"] != "wire":
            return False
        index = signal["bind"]
    return False


def classify(mode, module, graph):
    inactive = {}
    require(graph["module"] == TOP and graph["parameters"] == {"MODE": mode}, "wrong specialization")
    ports, signals = module["ports"], graph["signals"]
    require(ports.keys() == {k for k, v in signals.items() if v["role"] in ("input", "output")},
            "missing port")
    if mode < 3:
        require(zero(graph, signals["abandoned"]["drive"]), "abandoned is not constant")
        inactive["abandoned"] = "constant_zero"
        give, = ports["give_up"]["bits"]
        require(type(give) is int and all(give not in bits for cell in module["cells"].values()
                                         for bits in cell["connections"].values())
                and all(give not in p["bits"] for p in ports.values() if p["direction"] == "output"),
                "give_up still connected")
        inactive["give_up"] = "unused_input"
    if mode == 1:
        reg = signals["unknown_result"]
        driver = graph["nodes"][signals["uncertain"]["drive"]]
        require(reg["role"] == "register" and reg["domain"] == "rx"
                and all(zero(graph, reg[k]) for k in ("reset_value", "next"))
                and driver["op"] == "ref" and driver["signal"] == "unknown_result"
                and module["netnames"]["unknown_result"]["bits"] == ["0"], "unproved constant state")
        inactive["uncertain"] = "after_reset_zero"
    for key in inactive.keys() - {"give_up"}:
        require(ports[key] == dict(direction="output", bits=["0"]), f"not zero: {key}")
    return inactive


def resources(mode, module, graph, meta, record):
    inactive = classify(mode, module, graph)
    # Only the data reachability calculation gets a reduced port dictionary.
    # The mapped cells, SDC, timing queries and STA port inventory stay intact.
    def active(rows):
        return {k: v for k, v in rows.items() if k not in inactive}
    narrowed = dict(module, ports=active(module["ports"]))
    adjusted, design = deepcopy(meta), deepcopy(graph)
    if mode == 1:
        del design["signals"]["unknown_result"]
        reset, = (row for row in adjusted["timing"]["io_budgets"] if row["port"] == "rx_rst")
        require(reset["register_bits"] == 9, "wrong logical reset fanout")
        reset["register_bits"] -= 1
    resources = inventory.inspect(narrowed, adjusted, design, record["clocks"],
                                  record["chains"], active(record["ports"]))
    aliases, roles = {}, {}
    for cell, (row,) in resources["aliases"].items():
        key = row["signal"].removeprefix(TOP+".")
        name = key.split("[")[0]
        require(resources["registers"][cell] == ("tx_clk" if name in TX else "rx_clk"),
                f"wrong physical clock {name}")
        require(key not in aliases, "shared physical state")
        aliases[key] = cell
        if name == "prepared" or (mode > 1 and name == "committed"):
            roles[key] = "service"
        elif name == "effects":
            roles[key] = "observer"
        elif name in TX:
            roles[key] = "sender"
        else:
            roles[key] = "survives_lost"
    require(set(aliases) == {f"{k}[{i}]" for k in TX+RX if mode > 1 or k != "unknown_result"
                             for i in range(width(k))}, "wrong register partition")
    for counter, port in COUNTERS.items():
        for i, bit in enumerate(module["ports"][port]["bits"]):
            cell = aliases[f"{counter}[{i}]"]
            require(module["cells"][cell]["connections"]["Q"] == [bit], f"counter pin {port}")
            permitted = {f"{port}[{i}]"} | {aliases[f"{counter}[{j}]"]+"/D" for j in range(3)}
            fanout = {b for a, b in resources["pairs"] if a == cell+"/Q"}
            require(fanout <= permitted, "counter feedback")
    expected = {(aliases[a+"[0]"]+"/Q", aliases[b+"[0]"]+"/D") for a, b in CROSS}
    require({(c["cells"][0]+"/Q", c["cells"][1]+"/D") for c in record["chains"]} == expected,
            "wrong physical synchronizers")
    return resources, dict(inactive=inactive, cells=aliases, roles=roles)
