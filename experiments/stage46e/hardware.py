"""Keep two reset chains and require the mapped synchronization flops to remain wired."""
import json

from ..stage7a.runner import check_hierarchy, check_ports
from ..stage8c import bench, FORMATS
from ..stage8c.hardware import replay
from ..stage8c.structure import check_store, require
from ..stage13.hardware import logic
from .project import controls, hierarchy


def marked(module):
    return {bit for net in module["netnames"].values()
            if net.get("attributes", {}).get("ASYNC_REG") == "TRUE" for bit in net["bits"]}


def storage(raw, case, grouped, target):
    graph = hierarchy(case, grouped)
    check_hierarchy(raw, graph, netlist=True)
    top = raw[case.name]
    check_ports(top, case.inputs, case.outputs)
    for site in graph[case.name]:
        pins = top["cells"][site]["connections"]
        for domain, (pin, clock) in controls(case)[site].items():
            name = case.domains[case.clocks.index(clock)]
            require(pins[pin] == top["ports"][clock]["bits"]
                    and pins["rst_n"] == top["ports"]["rst_n"]["bits"]
                    and pins[f"xumi${domain}$reset"] == top["netnames"][f"xumi${name}$release"]["bits"][1:],
                    f"wrong parent release binding at {site}.{domain}")
    fifo = raw[graph[case.name][case.channels[0]]] if grouped else top
    clock = fifo["ports"]["clk_src" if grouped else case.clocks[0]]["bits"]
    matrix = [v for module in raw.values() for v in module["cells"].values() if v["type"] == "$mem_v2"]
    if target == "gates":
        regs = [v for v in fifo["cells"].values() if v["type"] == "$_DFFE_PP_"]
        require(not matrix and len(regs) == case.depth*case.width
                and all(r["connections"]["C"] == clock for r in regs), "expanded storage")
    else:
        require(len(matrix) == 1 and matrix[0] in fifo["cells"].values(), "expected one FIFO")
        check_store(matrix[0], case, clock)
    count = sum(len(marked(m)) for m in raw.values())
    require(count == 16+4*case.depth.bit_length(), f"unexpected raw marked bits {count}")
    return count


def mapped(module, c, grouped):
    nets = module["netnames"]
    check_ports(module, c.inputs, c.outputs)
    flip = {v["connections"]["Q"][0]: v for v in module["cells"].values() if "DFF" in v["type"]}
    seen = set()

    def bits(name):
        return nets[name]["bits"]

    def check(q, d, clock, release=False):
        cell = flip[q]
        pins = cell["connections"]
        domain = c.domains[c.clocks.index(clock)]
        expected = "rst_n" if release else f"xumi${domain}$reset"
        require(cell["type"] == ("$_DFF_PN1_" if release else "$_DFF_PP0_")
                and pins["C"] == bits(clock) and pins["D"] == [d] and pins["R"] == bits(expected),
                f"{c.name}: invalid synchronizer wiring at Q={q}")
        seen.add(q)

    for name, clock in zip(c.domains, c.clocks, strict=True):
        a, b = bits(f"xumi${name}$release")
        check(a, "0", clock, True)
        check(b, a, clock, True)
        require(bits(f"xumi${name}$reset") == [b], "release chain")
    startup = {}
    for index, site in enumerate(c.channels):
        prefix, link = (site+".", "link") if grouped else ("", site)
        names = {"reader_seen": ("src", "reader_up"), "writer_seen": ("dst", "writer_up")}
        if index == 0:
            names.update(rgray_sync=("src", "rgray"), wgray_sync=("dst", "wgray"))
            for direction in ("r", "w"):
                pointer = f"{prefix}{link}${direction}"
                binary, gray = bits(pointer+"bin"), bits(pointer+"gray")
                require(len(binary) == len(gray) == c.depth.bit_length()
                        and set(binary) & set(gray) == {binary[-1]} == {gray[-1]},
                        "expected shared Gray/binary high bit")
        else:
            names.update(ack_sync=("src", "ack"), req_sync=("dst", "req"))
        for label, (domain, peer) in names.items():
            clk = controls(c)[site][domain][1]
            first = bits(f"{prefix}xumi${link}${label}$meta")
            last = bits(f"{prefix}{link}${label}")
            inputs = bits(f"{prefix}{link}${peer}")
            require(len(first) == (c.depth.bit_length() if "gray" in label else 1), "sync width")
            if label.endswith("_seen"):
                require(startup.setdefault(clk, (first, last)) == (first, last),
                        "duplicated peer startup chain")
            for x, a, b in zip(inputs, first, last, strict=True):
                check(a, x, clk)
                check(b, a, clk)
    # Identical ready-after-release chains can be shared across both channels.
    require(marked(module) == seen, "missing or unexpected ASYNC_REG")
    return len(seen)


def hardware(work, case, events, grouped, fault):
    bench.prepare(work, case, events)
    outputs = {}
    for fmt in FORMATS:
        replay(work, case, events, fmt, fault)
        if fault:
            outputs[fmt] = dict(before=list(fault), after=list(fault))
            continue
        raw = json.loads((work/"raw.json").read_text())["modules"]
        after = json.loads((work/"mapped.json").read_text())["modules"]
        require(set(after) == {case.name}, "unflattened hierarchy")
        before = storage(raw, case, grouped, fmt)
        count = mapped(after[case.name], case, grouped)
        outputs[fmt] = dict(raw_async=before, mapped_async=count, **logic(after[case.name]))
    return outputs
