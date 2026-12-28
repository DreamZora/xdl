"""Trace the two unflattened Yosys fixtures independently of the package and binding report."""
from collections import Counter
import json
from pathlib import Path


def check(ok, detail):
    if not ok:
        raise ValueError(f"unexpected pipeline wiring: {detail}")


def ports(module, expected):
    """Positive widths are inputs, negative widths are outputs. Require unique wires."""
    wires = {}
    check(module["ports"].keys() == expected.keys(), module["ports"])
    for name, width in expected.items():
        port = module["ports"][name]
        check(port["direction"] == ("input" if width > 0 else "output"), name)
        check(len(port["bits"]) == abs(width) and not port.get("upto") and not port.get("offset"), name)
        wires[name] = port["bits"]
    bits = [bit for bus in wires.values() for bit in bus]
    check(all(type(bit) is int for bit in bits) and len(set(bits)) == len(bits), wires)
    return wires


def inspect(path: Path, top: str) -> dict:
    modules = json.loads(path.read_bytes())["modules"]
    check(top in ("Tagged", "Falling"), top)
    tagged = top == "Tagged"
    widths = (dict(clk=1, rst=1, ce=1, d=1, tag=1, q=-1, tag_q=-1) if tagged
              else dict(clk=1, rst=1, d=2, q=-2))
    pins = (dict(CK="clk", CLR="rst", EN="ce", D="d", TAG="tag", Q="q", TAG_Q="tag_q")
            if tagged else dict(CK="clk", CLR="!rst", D="d", Q="q"))
    cell = "Lab" + top
    outer = modules[top]
    check(len(outer["cells"]) == 1, f"{top} instance count")
    instance, = outer["cells"].values()
    check(instance["connections"] == ports(outer, widths), top)
    check(instance["type"] in modules, "missing wrapper")
    wrapper = modules[instance["type"]]
    wires = ports(wrapper, widths)
    children = list(wrapper["cells"].values())
    check(len(children) == (1 if tagged else 2), "wrapper cells")
    if not tagged:
        check(any(c["type"] == "$_NOT_" for c in children), "missing reset inversion")
        inv, = (c["connections"] for c in children if c["type"] == "$_NOT_")
        check(inv["A"] == wires["rst"] and len(inv["Y"]) == 1
              and type(inv["Y"][0]) is int and all(inv["Y"][0] not in b for b in wires.values()),
              "low reset inversion")
        wires["!rst"] = inv["Y"]
    check(cell in modules and any(c["type"] == cell for c in children), cell)
    physical, = (c for c in children if c["type"] == cell)
    check(physical["connections"] == {pin: wires[src] for pin, src in pins.items()}, cell)
    leaf = modules[cell]
    terminals = ports(leaf, {pin: widths[src.lstrip("!")] for pin, src in pins.items()})
    # Map each Q back to its own one-bit driver. Consume each exactly once,
    # so sharing a stage, skipping one or adding a hidden stage cannot pass.
    drivers = {}
    counts = Counter()
    for stage in leaf["cells"].values():
        kind, conn = stage["type"], stage["connections"]
        check(set(conn) == (set("CDERQ") if tagged else set("CDRQ")), kind)
        check(all(len(bus) == 1 and type(bus[0]) is int for bus in conn.values()), conn)
        check(conn["C"] == terminals["CK"] and conn["R"] == terminals["CLR"]
              and (not tagged or conn["E"] == terminals["EN"]), "control pins")
        bit = conn["Q"][0]
        check(bit not in drivers, "shared Q driver")
        drivers[bit] = kind, conn["D"][0]
        counts[kind] += 1
    chains = {}
    for reset in (0, 1):
        data, output, bit = ("TAG", "TAG_Q", 0) if tagged and reset else ("D", "Q", reset)
        expected = f"$_SDFFE_PP{reset}P_" if tagged else f"$_SDFF_NP{reset}_"
        cursor = terminals[output][bit]
        chain = []
        for _ in range(2 if tagged else 3):
            check(cursor in drivers, f"{output}[{bit}] missing stage")
            kind, cursor = drivers.pop(cursor)
            check(kind == expected, f"{output}[{bit}] {kind} vs {expected}")
            chain.append(kind)
        check(cursor == terminals[data][bit], f"{output}[{bit}] source")
        chains[f"{data}[{bit}] -> {output}[{bit}]"] = chain[::-1]
    check(not drivers, "unused state")
    if not tagged:
        counts["$_NOT_"] += 1
    return dict(cell=cell, pins=pins, chains=chains, counts=dict(counts))
