"""Inspect actual Yosys cell connections and cross-reference every emitted RTLIL site."""

from collections import Counter
import json

from experiments.stage36a.audit import memory
from experiments.stage36a.oracle import image
from experiments.stage36c import require
from experiments.stage36c.__main__ import digest

WIDTHS = dict(clk=1, rst=1, re=1, raddr=8, we=1, waddr=8, wdata=16, mask=16, q=16)
INIT = "".join(f"{x:016b}" for x in reversed(image()))


def load(work, phase):
    design = json.loads((work/f"{phase}.json").read_bytes())["modules"]["Ram"]
    require({name: len(p["bits"]) for name, p in design["ports"].items()} == WIDTHS
            and {n for n, p in design["ports"].items() if p["direction"] == "output"} == {"q"},
            f"wrong {phase} interface")
    return design


def locations(work, design, mode, writes):
    """The map, actual wire widths, RTLIL lines and Xumi token spans must agree."""
    inputs = (work/"Ram.xum").read_text().splitlines()
    output = (work/"source").read_text().splitlines()
    netmap = json.loads((work/"netmap.json").read_bytes())
    unit = netmap["definitions"]["Ram"]
    bank = unit["memories"]["cells"]
    direct = unit["netlists"]["rtlil"]
    require(netmap["format"] == "xumi-netmap-v1"
            and netmap["sources"] == {"Ram.xum": digest(work/"Ram.xum")}
            and netmap["images"] == {"DATA": digest(work/"data.hex")}
            and netmap["outputs"]["rtlil"] == dict(lines=len(output), sha256=digest(work/"source"))
            and (bank["address_width"], bank["depth"], bank["width"]) == (8, 256, 16)
            and bank["read"]["mode"] == "read_"+mode and bank["read"]["latency"] == 1
            and (bank["write"]["mask"] is not None) == (writes == "mask"),
            "stale word netmap")

    def token(obj, entry):
        pos = entry["source"]
        row, begin, end = (pos[k] for k in ("line", "column", "end_column"))
        require(obj["attributes"]["src"] == f"Ram.xum:{row}.{begin}-{row}.{end}",
                "wrong source span")
        return inputs[row-1][begin-1:end-1]

    refs = Counter()
    wires = direct["wires"] | unit["signals"]
    require(wires.keys() == design["netnames"].keys() and direct["cells"].keys() == design["cells"].keys(),
            "missing cell or wire")
    for name, wire in design["netnames"].items():
        entry = wires[name]
        line = entry.get("rtlil", entry)["line"]
        bits = len(wire["bits"])
        loc = token(wire, entry)
        if name in unit["signals"]:
            require(loc == name, "signal mapped to wrong declaration")
        require(entry["lsb"] == 0 and entry["msb"] == bits-1
                and output[line-1].strip().startswith(f"wire width {bits} ")
                and output[line-1].split()[-1].lstrip("\\") == name, "wrong wire site or width")

    for name, cell in design["cells"].items():
        entry = direct["cells"][name]
        kind, line = entry["type"], entry["line"]
        origin = token(cell, entry)
        refs[origin] += 1
        pin = {"$mem_v2": "RD_DATA", "$sdff": "Q"}.get(kind, "Y")
        target = entry["output"].lstrip("\\")
        require(output[line-1].strip() == f"cell {kind} {name}" and cell["type"] == kind
                and design["netnames"][target]["bits"] == cell["connections"][pin], "wrong cell site")
        if kind == "$mem_v2":
            require(bank["rtlil"] == dict(name=name, line=line) and entry["source"] == bank["source"]
                    and origin == "cells", "lost memory declaration")
        if kind == "$sdff":
            port = "write" if target.endswith(("$lanes_q", "$data_q")) else "read"
            require(entry["source"] == bank[port]["source"], "wrong register origin")
            if target in direct["wires"]:
                require(wires[target]["source"] == entry["source"], "wrong register wire origin")
    return dict(cells_by_token=dict(refs), wires=len(wires), netmap=digest(work/"netmap.json"))


def fanout(design, bits):
    consumers = []
    for cell in design["cells"].values():
        for port, arg in cell["connections"].items():
            if cell["port_directions"][port] == "input" and set(bits).intersection(arg):
                require(bits == arg, "partial RAM read consumer")
                consumers.append(cell["type"]+"."+port)
    return sorted(consumers)


def ports(design, sync, always_read=False):
    ram, = [c for c in design["cells"].values() if c["type"] == "$mem_v2"]
    p, pins = ram["parameters"], ram["connections"]
    io = {n: arg["bits"] for n, arg in design["ports"].items()}
    spec = dict(WIDTH=16, SIZE=256, ABITS=8, OFFSET=0, RD_PORTS=1, WR_PORTS=1,
                WR_CLK_ENABLE=1, WR_CLK_POLARITY=1, RD_CLK_ENABLE=int(sync), RD_CE_OVER_SRST=0,
                RD_COLLISION_X_MASK=0, RD_TRANSPARENCY_MASK=0)
    require(all(int(p[k], 2) == v for k, v in spec.items()) and p["INIT"] == INIT
            and p["RD_INIT_VALUE"] == "x"*16, "wrong memory parameters or image")
    require(pins["WR_ADDR"] == io["waddr"] and pins["WR_DATA"] == io["wdata"]
            and pins["WR_CLK"] == io["clk"] and len(pins["WR_EN"]) == 16
            and pins["RD_ADDR"] == io["raddr"] and len(pins["RD_DATA"]) == 16
            and pins["RD_ARST"] == ["0"], "wrong memory pin")
    if sync:
        enable = ["1"] if always_read else io["re"]
        require(pins["RD_CLK"] == io["clk"] and p["RD_CLK_POLARITY"] == "1"
                and pins["RD_EN"] == enable and pins["RD_SRST"] == io["rst"]
                and p["RD_SRST_VALUE"] == "0"*16, "wrong synchronous read controls")
    else:
        require(pins["RD_EN"] == ["1"] and pins["RD_SRST"] == ["0"], "unexpected read control")
    return dict(sync=sync, q_direct=pins["RD_DATA"] == io["q"], enable="re" if sync and not always_read else "1",
                fanout=fanout(design, pins["RD_DATA"]), write_enables=len(set(pins["WR_EN"])))


def forwarding(raw):
    """The old word is sampled unconditionally. Read hold belongs to the final mux."""
    def pins(kind):
        return [c["connections"] for c in raw["cells"].values() if c["type"] == kind]

    def named(name):
        return raw["netnames"][f"xumi$cells$ram${name}_q"]["bits"]

    ram, = pins("$mem_v2")
    same, = pins("$eq")
    io = {n: arg["bits"] for n, arg in raw["ports"].items()}
    require(same["A"] == io["raddr"] and same["B"] == io["waddr"], "wrong collision check")
    samples = dict(old=ram["RD_DATA"], same=same["Y"], lanes=ram["WR_EN"],
                   data=io["wdata"], re=io["re"], previous=io["q"])
    for role, data in samples.items():
        flop, = [p for p in pins("$sdff") if p["Q"] == named(role)]
        require(flop["D"] == data, f"wrong {role} source")
    final, = [p for p in pins("$mux") if p["Y"] == io["q"]]
    collision, = [p for p in pins("$mux") if p["Y"] == final["B"]]
    require(final["S"] == named("re") and final["A"] == named("previous")
            and collision["S"] == named("same") and collision["A"] == named("old"), "wrong hold or bypass")


def audit(work, mode, writes, trial):
    raw = load(work, "raw")
    sites = locations(work, raw, mode, writes)
    widths = []
    for cell in raw["cells"].values():
        if cell["type"] != "$sdff":
            continue
        pin, p = cell["connections"], cell["parameters"]
        size = len(pin["Q"])
        require(size == int(p["WIDTH"], 2) == len(pin["D"])
                and pin["CLK"] == raw["ports"]["clk"]["bits"] and pin["SRST"] == raw["ports"]["rst"]["bits"]
                and p["CLK_POLARITY"] == p["SRST_POLARITY"] == "1" and p["SRST_VALUE"] == "0"*size,
                "wrong read flop width, clock or reset")
        widths.append(size)
    require(sorted(widths) == ([1, 1, 16, 16, 16, 16] if trial else [16]), "unexpected read state")
    if trial:
        forwarding(raw)
    direct = ports(raw, False)
    early = ports(load(work, "early"), False)
    coarse = ports(load(work, "coarse"), mode == "old" or trial, trial)
    require(direct["fanout"] == early["fanout"] and coarse["q_direct"] == (mode == "old"),
            "unexpected read fanout or output stage")
    require(coarse["write_enables"] == (16 if writes == "mask" else 1), "wrong lane grouping")
    if trial:
        require(early["fanout"] == ["$sdff.D"] and coarse["fanout"] == ["$and.A", "$mux.A"],
                "missing old word register")
    return dict(**sites, read_flops=sorted(widths), direct=direct, early=early, coarse=coarse)


def block(work, always_read=False):
    mapped = load(work, "mapped")
    ram = memory(mapped["cells"], "SB_RAM40_4K", False)
    pins = ram["connections"]
    io = {n: arg["bits"] for n, arg in mapped["ports"].items()}
    require(pins["RCLK"] == pins["WCLK"] == io["clk"] and pins["RCLKE"] == (["1"] if always_read else io["re"])
            and pins["RADDR"] == io["raddr"] + ["0"]*3 and pins["RE"] == pins["WE"] == ["1"]
            and all(len(pins[k]) == 16 for k in ("WDATA", "RDATA", "MASK")), "wrong block pins")
    return 4096
