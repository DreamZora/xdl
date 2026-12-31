"""Inspect raw Yosys connectivity independently of the Xumi source map."""
from collections import Counter
import re

from ..stage7a.runner import check_hierarchy, check_ports


def require(condition, message):
    if not condition:
        raise ValueError(message)


def domains(name):
    """domain -> (clock, rising, external reset)"""
    if name == "Producer":
        return {"tx": ("c", True, "clear_n")}
    if name == "Consumer":
        return {"rx": ("c", False, "clear_n")}
    src, dst = ("ingress", "egress") if name in ("Twins", "Relay") else ("src", "dst")
    return {src: ("clk_src", True, "rst_n"), dst: ("clk_dst", False, "rst_n")}


def bindings(module, instances):
    """Each child's internal reset is the parent's second stage for that clock."""
    for instance, child in instances.items():
        parent = module["ports"]
        pins = module["cells"][instance]["connections"]
        for local, (clk, rising, external) in domains(child).items():
            remote, name = ("ingress", "clk_src") if rising else ("egress", "clk_dst")
            release = module["netnames"][f"xumi${remote}$release"]["bits"]
            require(pins[clk] == parent[name]["bits"] and pins[external] == parent["rst_n"]["bits"]
                    and pins[f"xumi${local}$reset"] == release[1:],
                    f"incorrect clock or reset on {instance}.{local}")


def check_store(cell, design, clock):
    params = cell["parameters"]
    expected = dict(SIZE=design.depth, WIDTH=design.width, WR_PORTS=1, RD_PORTS=1,
                    WR_CLK_ENABLE=1, WR_CLK_POLARITY=1, RD_CLK_ENABLE=0)
    actual = {k: int(params[k], 2) for k in expected}
    require(actual == expected and params["INIT"] == "x" * (design.depth*design.width)
            and cell["connections"]["WR_CLK"] == clock, f"incorrect 1R1W storage {actual}")


def registers(cells, modules, gates, design, clock):
    """Map every scalar register bit to D, clock, edge, reset, polarity and value."""
    state = {}
    stores = Counter()
    for cell in cells.values():
        kind = cell["type"]
        pins = cell["connections"]
        if kind in modules:
            continue
        if gates:
            require(all(len(bits) == 1 for bits in pins.values()), f"non-bit gate {kind}")
            if kind == "$_DFFE_PP_":
                require(pins["C"] == clock, "FIFO array writes on wrong clock")
                stores["dffe"] += 1
                continue
            if kind in {"$_AND_", "$_OR_", "$_XOR_", "$_NOT_", "$_MUX_"}:
                continue
            ff = re.fullmatch(r"\$_DFF_([PN])([PN])([01])_", kind)
            require(ff, f"unexpected gate {kind}")
            clk, rst = pins["C"], pins["R"]
            rising, high, value = ff[1] == "P", ff[2] == "P", ff[3]
        elif kind == "$adff":
            params = cell["parameters"]
            clk, rst = pins["CLK"], pins["ARST"]
            rising, high = int(params["CLK_POLARITY"], 2), int(params["ARST_POLARITY"], 2)
            value = params["ARST_VALUE"][::-1]
        elif kind == "$mem_v2":
            check_store(cell, design, clock)
            stores["mem"] += 1
            continue
        else:
            require(kind in {"$and", "$or", "$xor", "$not", "$logic_and", "$logic_not",
                             "$eq", "$ne", "$add", "$mux"}, f"unexpected raw cell {kind}")
            continue
        for q, d, initial in zip(pins["Q"], pins["D"], value, strict=True):
            require(q not in state, "multiply driven register")
            state[q] = (d, clk, rising, rst, high, initial)
    return state, stores


def inspect_module(name, module, design, modules, gates):
    nets = module["netnames"]
    parent = name == design.top
    members = design.graph[name]
    bindings(module, members)
    state, stores = registers(module["cells"], modules, gates, design,
                              nets.get("clk_src", {}).get("bits"))
    marked = {k for k, net in nets.items() if net.get("attributes", {}).get("ASYNC_REG") == "TRUE"}
    clocks, controls, expected = {}, {}, {}
    for domain, (clk, rising, external) in domains(name).items():
        clock = nets[clk]["bits"]
        clocks[clock[0]] = domain
        reset = nets[f"xumi${domain}$reset"]["bits"]
        controls[domain] = (clock, rising, reset, True)
        if not parent:
            require(module["ports"][f"xumi${domain}$reset"]["bits"] == reset, f"{name}: reset input")
            continue
        stages = f"xumi${domain}$release"
        first, second = nets[stages]["bits"]
        require(reset == [second] and stages in marked, f"{name}.{domain}: release source")
        expected[first] = ("0", clock, rising, nets[external]["bits"], False, "1")
        expected[second] = (first, *expected[first][1:])

    if name.startswith("AsyncFifo") or name == "EventBridge":
        channels = {"reader_seen": ("src", "reader_up"), "writer_seen": ("dst", "writer_up")}
        if design.depth == 1:
            channels.update(req_sync=("dst", "req"), ack_sync=("src", "ack"))
        else:
            channels.update(wgray_sync=("dst", "wgray"), rgray_sync=("src", "rgray"))
        for k, (domain, peer) in channels.items():
            target = f"link${k}"
            meta = f"xumi${target}$meta"
            require({meta, target} <= marked, f"{name}: missing ASYNC_REG for {k}")
            peer_bits = nets[f"link${peer}"]["bits"]
            width = design.depth.bit_length() if "gray" in k else 1
            require(len(peer_bits) == width, f"{name}: wrong synchronizer width for {k}")
            for a, b, p in zip(nets[meta]["bits"], nets[target]["bits"], peer_bits, strict=True):
                expected[a] = (p, *controls[domain], "0")
                expected[b] = (a, *controls[domain], "0")

    counts = Counter()
    for bit, wanted in expected.items():
        require(state.get(bit) == wanted, f"{name} Q={bit}: expected {wanted}, got {state.get(bit)}")
    for bit, (_, clk, rising, reset, high, initial) in state.items():
        domain = clocks[clk[0]]
        if bit not in expected:
            require((clk, rising, reset, high) == controls[domain], f"{name}: incorrect controls Q={bit}")
        counts["rising" if rising else "falling"] += 1
    return counts + stores


def mapped_sync(module, design):
    """After flattening keep ASYNC_REG labels and the two flip-flops in series."""
    nets = module["netnames"]
    flip = {v["connections"]["Q"][0]: v for v in module["cells"].values() if "DFF" in v["type"]}
    seen = set()

    def chain(label, first, second, edge, release=False):
        clk, polarity, domain = edge
        rst = "rst_n" if release else f"xumi${domain}$reset"
        kind = "$_DFF_" + polarity + ("N1_" if release else "P0_")
        for bit in (first, second):
            cell = flip[bit]
            conn = cell["connections"]
            require(cell["type"] == kind and conn["C"] == nets[clk]["bits"]
                    and conn["R"] == nets[rst]["bits"] and bit not in seen,
                    f"{label}: wrong mapped stages")
            seen.add(bit)
        require(flip[second]["connections"]["D"] == [first], f"{label}: broken mapped chain")
        if release:
            require(flip[first]["connections"]["D"] == ["0"], "wrong release shift direction")

    edges = {}
    for domain, (clk, rising, _) in domains(design.top).items():
        edges[rising] = (clk, "P" if rising else "N", domain)
        label = f"xumi${domain}$release"
        chain(label, *nets[label]["bits"], edges[rising], release=True)
    if design.depth:
        prefix = "queue." if design.top == "Relay" else ""
        for label in (("reader_seen", "writer_seen", "ack_sync", "req_sync") if design.depth == 1
                      else ("reader_seen", "writer_seen", "rgray_sync", "wgray_sync")):
            meta = nets[f"{prefix}xumi$link${label}$meta"]["bits"]
            final = nets[f"{prefix}link${label}"]["bits"]
            edge = edges[label in ("reader_seen", "ack_sync", "rgray_sync")]
            for first, second in zip(meta, final, strict=True):
                chain(label, first, second, edge)
    marked = {bit for v in nets.values() if v.get("attributes", {}).get("ASYNC_REG") == "TRUE"
              for bit in v["bits"]}
    require(marked == seen, "lost or unexpected ASYNC_REG after synthesis")
    return len(seen)


def inspect(raw, mapped, design, target):
    check_hierarchy(raw, design.graph, netlist=True)
    check_ports(raw[design.top], design.inputs, design.outputs)
    gates = target == "gates"
    counts = Counter()
    for name, unit in raw.items():
        counts.update(inspect_module(name, unit, design, raw, gates))
    fifo = design.depth > 1
    storage = design.depth*design.width if fifo else 0
    # Per clock: 2 release stages, optional 2 peer-release samples, plus either
    # 1 local toggle and 2 samples, or binary/Gray pointers and 2 remote samples.
    n = 2 + (2 + (4*design.depth.bit_length() if fifo else 3) if design.depth else 0)
    family = design.top in ("Relay", "Twins")
    expected = Counter(rising=n+16*family, falling=n+24*family,
                       mem=int(fifo and not gates), dffe=storage if gates else 0)
    require(counts == expected, f"{design.name} {target}: {counts} != {expected}")
    require(set(mapped) == {design.top}, "not flattened")
    check_ports(mapped[design.top], design.inputs, design.outputs)
    types = Counter(c["type"] for c in mapped[design.top]["cells"].values())
    require(all(t == "$scopeinfo" or (t.startswith("$_") and "LATCH" not in t)
                for t in types), f"unexpected mapped cells: {types}")
    return dict(raw=dict(counts), mapped_async=mapped_sync(mapped[design.top], design),
                mapped_ff=sum(n for t, n in types.items() if "DFF" in t),
                mapped_cells=sum(types.values()) - types["$scopeinfo"])
