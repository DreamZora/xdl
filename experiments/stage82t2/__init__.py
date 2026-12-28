"""Trace every structurally reachable data endpoint independently of OpenSTA."""
from collections import Counter
from functools import lru_cache
from pathlib import Path

from ..stage7a.runner import check_ports
from ..stage82patch.oracle import ports, require

HERE = Path(__file__).resolve().parent
FF = "sg13g2_dfrbpq_1"


def pins(top, direction):
    return {name if len(p["bits"]) == 1 else f"{name}[{i}]": bit
            for name, p in top["ports"].items() if p["direction"] == direction
            for i, bit in enumerate(p["bits"])}


def trace(top, library, modified):
    check_ports(top, *ports(modified))
    inputs, outputs = pins(top, "input"), pins(top, "output")
    clock = inputs.pop("clk")
    start, end = {bit: name for name, bit in inputs.items()}, outputs.copy()
    regs, drivers = [], {}
    require(len(start) == len(inputs), "aliased inputs")
    cells = Counter()
    for name, cell in top["cells"].items():
        kind, edges = cell["type"], cell["connections"]
        if kind == "$scopeinfo":
            require(not edges, "metadata has pins")
            continue
        cells[kind] += 1
        physical = library[kind]["ports"]
        require(set(edges) == set(physical), (kind, edges))
        if kind == FF:
            require(edges["CLK"] == [clock] and edges["RESET_B"] == ["1"], (name, edges))
            d, = edges["D"]
            q, = edges["Q"]
            require(q not in start, name)
            start[q] = name+"/Q"
            end[name+"/D"] = d
            regs.append(name)
        else:
            def bits(direction):
                return [b for pin, values in edges.items() if physical[pin]["direction"] == direction for b in values]
            out, = bits("output")
            require(out not in drivers, name)
            drivers[out] = bits("input")
    require(len(regs) == 89+modified and not (start.keys() & drivers.keys()), regs)

    @lru_cache(None)
    def upstream(bit):
        if bit in start:
            return {start[bit]}
        if bit in ("0", "1"):
            return set()
        return set().union(*(upstream(b) for b in drivers[bit]))

    paths = {(s, e) for e, bit in end.items() for s in upstream(bit)}
    require({s for s, _ in paths} == set(start.values()), "unused source")
    require({e for _, e in paths} == set(end), "undriven endpoint")
    require({e for s, e in paths if s == "rst" and "/" not in e} == set(outputs), "reset mask")
    if modified:
        require(sum(s == "rd_post" and "/" in e for s, e in paths) >= 13, "bypass")
    return dict(regs=sorted(regs), cells=dict(cells), inputs=sorted(inputs),
                outputs=sorted(outputs), pairs=sorted(paths))
