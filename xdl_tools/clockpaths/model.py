"""Resolve top-level clock intent and locate named XDL stages through real Q pins."""

from xdl_tools.timing import REGISTER, identifier, ns, require
from experiments.constraints.modes.measure import fs

DFF = REGISTER["cell"]
GATES = {"sg13g2_inv_1": ("Y", True), "sg13g2_buf_1": ("X", False)}


def clocks(meta, spec):
    required = {"kind", "source", "target"}
    extras = {"unknown": set(), "asynchronous": {"waive", "reason"}, "generated": {"divide_by"}}
    kind = spec.get("kind")
    require(isinstance(kind, str) and kind in extras and set(spec) == required | extras[kind],
            "E_RELATION", f"wrong fields: {spec}")
    source, target = identifier(spec["source"]), identifier(spec["target"])
    timing = meta["timing"]
    require(timing["format"] == "xdl-timing-v1" and timing["instance"] == meta["top"] and timing["level"] == "L0"
            and timing["scenario"] == "default" and timing["clock_relations"] == "unverified"
            and timing["sta"] == "not_run" and not timing["exceptions"] and not timing["io_budgets"],
            "E_TIMING", "expected default L0 clock declarations without exceptions or I/O budgets")
    ports = {item["port"]: item for item in timing["clocks"]}
    require(not timing["unconstrained_clocks"] and len(timing["clocks"]) == 2
            and set(ports) == {source, target} and source != target, "E_CLOCK",
            f"expected exactly {source} and {target}, got {list(ports)}")
    result = {}
    for name in (source, target):
        row = ports[name]
        period, rise, fall = (ns(row[k+"_ns"]) for k in ("period", "rise", "fall"))
        require(row["bit"] == 0 and row["direction"] == "input" and row["sources"]
                and 0 <= fs(rise) < fs(fall) < fs(period), "E_CLOCK", f"wrong waveform {name}")
        result[name] = dict(period=period, rising=rise, falling=fall, sources=row["sources"],
                            generated=kind == "generated" and name == target)
    if kind == "generated":
        p = fs(result[source]["period"])
        require(type(spec["divide_by"]) is int and spec["divide_by"] == 2
                and fs(result[target]["period"]) == 2*p
                and all(fs(c["rising"]) == 0 and 2*fs(c["falling"]) == fs(c["period"])
                        for c in result.values()), "E_GENERATED",
                f"{source} -> {target}: expected divide by two, zero phase and 50% duty")
    return result


def chains(meta, graph, timing, spec):
    """Logical expectations come from Rust IR before looking at the mapped circuit."""
    top = meta["top"]
    root = {(b["instance"], b["port"]): b["root_port"] for b in meta["timing"]["clock_bindings"]}
    require(len(root) == len(meta["timing"]["clock_bindings"]), "E_CLOCK", "ambiguous instance clock")
    result = []
    for path, definition in sorted(meta["paths"].items()):
        unit = graph.get("definitions", {top: graph})[definition]
        mapped = meta["definitions"][definition]
        for name, sync in sorted(unit.get("sync_level", {}).items()):
            key = f"{path}.{name}"
            start = sync["source"]
            stages = sync["stages"]
            require(len(stages) == 2 and stages[1] == name
                    and mapped["generated"][stages[0]]["role"] == "sync_meta"
                    and mapped["signals"][name]["role"] == "sync_level",
                    "E_CHAIN", f"{key}: expected two synchronization stages")
            objects = [start, *stages]
            roles = [unit["signals"][obj] for obj in objects]
            require(all(item["width"] == 1 and item["role"] in ("register", "released") for item in roles),
                    "E_CHAIN", f"{key}: need a scalar source register and two registered stages")
            domains = [unit["domains"][item["domain"]] for item in roles]
            ports = [d["clock"] if path == top else root.get((path, d["clock"])) for d in domains]
            edges = [d["edge"] for d in domains]
            require(set(ports) == timing.keys() and ports[1] == ports[2] and edges[1] == edges[2]
                    and set(edges) <= {"rising", "falling"}, "E_DOMAIN", f"{key}: {ports} {edges}")
            pair = f"{path}.{start} -> {path}.{stages[0]}"
            result.append(dict(instance=path, key=key, file=unit["source"], at=sync["at"],
                               signals=objects, clocks=ports, edges=edges, first=pair, waived=False))
    require(result, "E_CHAIN", "no two-stage register crossings in the elaborated design")
    if spec["kind"] == "asynchronous":
        selected = spec["waive"]
        require(isinstance(spec["reason"], str) and spec["reason"].strip() and isinstance(selected, list)
                and selected and all(isinstance(s, str) for s in selected) and len(set(selected)) == len(selected)
                and set(selected) <= {c["first"] for c in result}, "E_WAIVER",
                "need a reason and distinct, exact source -> first-stage paths")
        for chain in result:
            chain["waived"] = chain["first"] in selected
    return result


def bind(module, paths):
    """Reject lost state, second-stage aliasing, missing marks or wrong physical edges."""
    q, buffers = {}, {}
    for key, cell in module["cells"].items():
        kind, pins = cell["type"], cell["connections"]
        if kind == DFF:
            bit, = pins["Q"]
            require(type(bit) is int and bit not in q, "E_PIN", f"{key}: nonunique Q")
            q[bit] = identifier(key)
        elif kind in GATES:
            pin, negative = GATES[kind]
            buffers[pins[pin][0]] = pins["A"][0], negative

    def origin(bit):
        visited, inverted = set(), False
        while bit in buffers:
            require(bit not in visited, "E_PATH", f"cycle at {bit}")
            visited.add(bit)
            bit, inv = buffers[bit]
            inverted ^= inv
        return bit, inverted

    sinks = set()
    for chain in paths:
        cells = []
        prefix = chain["instance"].partition(".")[2]
        previous = None
        for i, signal in enumerate(chain["signals"]):
            name = f"{prefix}.{signal}" if prefix else signal
            net = module["netnames"].get(name)
            require(net and len(net["bits"]) == 1, "E_PATH", f"{name}: missing unique bit")
            bit, inverted = origin(net["bits"][0])
            require(not inverted and bit in q, "E_PATH", f"{name}: no direct Q or buffered Q")
            cell = q[bit]
            pins = module["cells"][cell]["connections"]
            clock = chain["clocks"][i]
            edge = chain["edges"][i]
            expected = (module["ports"][clock]["bits"][0], edge == "falling")
            require(origin(pins["CLK"][0]) == expected, "E_EDGE", f"{name}: expected {edge}({clock})")
            if i:
                require(net["attributes"].get("ASYNC_REG") == "TRUE" and cell not in sinks,
                        "E_MARKER", f"{name}: shared or unmarked synchronizer")
                require(origin(pins["D"][0]) == (previous, False), "E_PATH",
                        f"{name}: D does not follow {cells[-1]}/Q")
                sinks.add(cell)
            cells.append(cell)
            previous = bit
        require(len(set(cells)) == 3, "E_PATH", f"{chain['key']}: aliased state")
        chain["cells"] = cells


def board(top, module, spec):
    """Provide a structural divider only for the explicit generated-clock relation."""
    generated = spec["kind"] == "generated"
    target, source = spec["target"], spec["source"]
    ports = module["ports"]
    reserved = {"dut"}
    if generated:
        reserved.update({"xdl_div_reset_n", "xdl_feedback", "feedback", "divider"})
    require(not reserved.intersection(ports) and top != "XdlClockBoard", "E_BOARD", "wrapper name conflict")
    external = [identifier(name) for name in ports if not generated or name != target]
    declarations = []
    for name in external:
        entry = ports[name]
        width = len(entry["bits"])
        shape = f"[{width-1}:0] " if width > 1 else ""
        declarations.append(f"  {entry['direction']} {shape}{name};")
    if generated:
        external.append("xdl_div_reset_n")
        declarations.extend([
            "  input xdl_div_reset_n;",
            f"  wire {target}, xdl_feedback;",
            f"  sg13g2_inv_1 feedback(.A({target}), .Y(xdl_feedback));",
            f"  {DFF} divider(.CLK({source}), .RESET_B(xdl_div_reset_n), .D(xdl_feedback), .Q({target}));",
        ])
    links = ", ".join(f".{name}({name})" for name in ports)
    return "\n".join([f"module XdlClockBoard({', '.join(external)});", *declarations,
                      f"  {identifier(top)} dut({links});", "endmodule", ""])


def verify_board(wrapper, top, ports, spec):
    cells = wrapper["cells"]
    external = {k: p["bits"] for k, p in wrapper["ports"].items()}
    pins = cells["dut"]["connections"]
    require(cells["dut"]["type"] == top and pins.keys() == ports.keys()
            and all(pins[p] == external[p] for p in pins if p in external), "E_BOARD", "dut pins")
    if spec["kind"] != "generated":
        require(cells.keys() == {"dut"} and pins.keys() == external.keys(), "E_BOARD", "expected direct inputs")
        return
    require(cells.keys() == {"dut", "feedback", "divider"}
            and external.keys() == (ports.keys() - {spec["target"]}) | {"xdl_div_reset_n"},
            "E_BOARD", "unexpected wrapper ports")
    divider, inv = cells["divider"], cells["feedback"]
    d, f = divider["connections"], inv["connections"]
    require(divider["type"] == DFF and inv["type"] == "sg13g2_inv_1"
            and d["Q"] == f["A"] == pins[spec["target"]] and d["D"] == f["Y"]
            and d["CLK"] == external[spec["source"]] and d["RESET_B"] == external["xdl_div_reset_n"]
            and len({d[p][0] for p in ("Q", "D", "CLK", "RESET_B")}) == 4,
            "E_BOARD", "wrong divider, source, reset or feedback")
