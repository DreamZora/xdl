"""Replay the small cell vocabulary of the post-proc Yosys hierarchy.

Each bit carries the packed time history of one wire. Every instantiated
path executes separately. Only rising-edge feed-forward logic is supported.
"""
from collections import Counter
from functools import cache

from . import TOP


def bits(port):
    return port["bits"]


def replay(units, rows, expected):
    mask = (1 << len(rows))-1
    seen = Counter()

    @cache
    def plan(name):
        d = units[name]
        inputs = {k: bits(v) for k, v in d["ports"].items() if v["direction"] == "input"}
        outputs = {k: bits(v) for k, v in d["ports"].items() if v["direction"] == "output"}
        ports = [b for pin in inputs.values() for b in pin]
        out = [b for pin in outputs.values() for b in pin]
        clock, = inputs["clk"]
        available = set(ports) | {"0", "1"}
        operations = []
        pending = list(d["cells"].values())
        while pending:
            rest = []
            for cell in pending:
                kind, c = cell["type"], cell["connections"]
                if kind in units:
                    execute, names, results = plan(kind)
                    if c["clk"] != [clock] or set(c) != names.keys() | results.keys():
                        raise ValueError("wrong hierarchy or clock")
                    source = [b for pin in names for b in c[pin]]
                    dest = [b for pin in results for b in c[pin]]
                else:
                    execute = primitive(kind, cell["parameters"], c, clock, mask)
                    source = [b for pin in sorted(c) if pin not in ("Y", "Q") for b in c[pin]]
                    dest = c["Y"] if "Y" in c else c["Q"]
                if not available.issuperset(source):
                    rest.append(cell)
                    continue
                if available.intersection(dest) or len(set(dest)) != len(dest):
                    raise ValueError("multiple drivers")
                available.update(dest)
                operations.append((source, dest, execute))
            if len(rest) == len(pending):
                raise ValueError("feedback or undriven logic")
            pending = rest
        if not available.issuperset(out):
            raise ValueError("missing observation")

        def run(values):
            seen[name] += 1
            state = dict(zip(ports, values, strict=True))
            state.update({"0": 0, "1": mask})
            for source, dest, execute in operations:
                value = execute([state[b] for b in source])
                state.update(zip(dest, value, strict=True))
            return [state[b] for b in out]

        return run, inputs, outputs

    run, inputs, outputs = plan(TOP)
    def histories(pins, index):
        return [sum(((row[index][key] >> bit) & 1) << n for n, row in enumerate(rows))
                if key != "clk" else mask for key in pins for bit in range(len(pins[key]))]

    result = run(histories(inputs, 0))
    if result != histories(outputs, 1) or seen != expected:
        raise ValueError("incorrect output history or physical instance count")
    return sum(seen.values())-1


def primitive(kind, params, wires, clock, mask):
    # Operands arrive in sorted input-port order. Histories represent post-edge values.
    if kind in ("$not", "$_NOT_"):
        return lambda x: [a ^ mask for a in x]
    if kind in ("$and", "$_AND_"):
        width = len(wires["A"])
        return lambda x: [a & b for a, b in zip(x[:width], x[width:], strict=True)]
    if kind == "$mux":
        width = len(wires["A"])
        return lambda x: [(a & ~x[-1]) | (b & x[-1])
                          for a, b in zip(x[:width], x[width:-1], strict=True)]
    if kind == "$_SDFF_PP0_" and wires["C"] == [clock]:
        return lambda x: [x[1] & ~x[2]]
    if kind in ("$dff", "$sdff") and params["CLK_POLARITY"] == "1" and wires["CLK"] == [clock]:
        if kind == "$dff":
            return lambda x: x[1:]
        if params["SRST_POLARITY"] == "1" and int(params["SRST_VALUE"], 2) == 0:
            return lambda x: [a & ~x[-1] for a in x[1:-1]]
    raise ValueError(f"unverified Yosys primitive {kind}")
