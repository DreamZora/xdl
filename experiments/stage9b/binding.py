"""Check the logical register and replace only its mapped leaf definition."""
from hashlib import sha256

from . import identifier, require

CONTRACT = dict(contract="RegEnableReset@1", width=1, edge="rising", reset="sync_high_first")
INPUTS = {"clk", "enable", "rst", "data"}
ARCS = ("clk_q", "setup_data", "setup_enable", "setup_reset", "hold_data",
        "hold_enable", "hold_reset", "interconnect")


def select(target):
    config = target.primitive.config
    wanted = target.device.config["register"]
    where = f"{config['instance']} {target.primitive.name} registers.{wanted}"
    require(all(config.get(k) == v and type(config[k]) is type(v) for k, v in CONTRACT.items()),
            "E_CONTRACT", where)
    matches = [reg for reg in config["registers"] if reg["name"] == wanted]
    require(matches, "E_MISSING", where)
    require(len(matches) == 1, "E_AMBIGUOUS", where)
    reg = matches[0]
    require(reg["device"] == target.device.name, "E_DEVICE", where)
    return reg


def check_register(block):
    """Check the actual storage update, including reset priority, before substitution."""
    sig = block["signals"]
    domain = block["domains"]["default"]
    reset = domain["reset"]
    require(domain["edge"] == "rising" and domain["clock"] == "clk" and
            (reset["signal"], reset["mode"], reset["active_high"], reset["priority"]) ==
            ("rst", "sync", True, "before_update"), "E_DOMAIN", block["source"])
    ports = {k: (v["direction"], v["type"], v["width"]) for k, v in sig.items() if v["direction"]}
    want = {k: ("input", "clock" if k == "clk" else "bit", 1) for k in INPUTS}
    require(ports == want | {"q": ("output", "bit", 1)}, "E_PORTS", block["source"])
    regs = [k for k, v in sig.items() if v["role"] == "register"]
    require(len(regs) == 1, "E_STORAGE", block["source"])
    reg = regs[0]
    nodes = {n["id"]: n for n in block["nodes"]}
    update = nodes[sig[reg]["next"]]
    driver = nodes[sig["q"]["drive"]]
    require(sig[reg]["reset_value"] == 0 and sig[reg]["width"] == 1 and
            driver["op"] == "ref" and driver["signal"] == reg and
            update["op"] == "mux" and
            [nodes[i].get("signal") for i in update["args"]] == ["enable", "data", reg],
            "E_BEHAVIOR", f"{block['source']}:{sig[reg]['at']['line']}")


def render(logical, reg):
    """Only pin references or a bitwise OR of named inputs are permitted."""
    ports = reg["inputs"]
    outputs = reg["outputs"]
    require(len(ports) == 4 and len(outputs) == 1 and list(outputs.values()) == ["q"]
            and not set(ports).intersection(outputs), "E_PIN", reg["name"])
    used = set()
    assignments = []
    for name, terms in sorted(ports.items()):
        require(isinstance(terms, list) and 1 <= len(terms) <= 2 and
                all(t in INPUTS for t in terms), "E_PIN", f"{reg['name']}.{name}")
        used.update(terms)
        assignments.append(f".{identifier(name)}({' | '.join(terms)})")
    require(used == INPUTS, "E_PIN", f"missing {sorted(INPUTS-used)}")
    assignments.append(f".{identifier(next(iter(outputs)))}(q)")
    return (f"module {identifier(logical)}(input wire clk, rst, enable, data, output wire q);\n"
            f"    {identifier(reg['cell'])} physical({', '.join(assignments)});\nendmodule\n")


def bind(config, reg, source, graph, mapping, timing):
    top, path, leaf = graph["top"], config["instance"], config["logical"]
    require(mapping["outputs"]["v"]["sha256"] == sha256(source.encode()).hexdigest(),
            "E_STALE_RTL", path)
    # This adapter replaces one definition only if there is exactly one use.
    require(mapping["paths"] == {top: top, path: leaf} and path.startswith(top+"."),
            "E_INSTANCE", path)
    check_register(graph["definitions"][leaf])
    site = mapping["definitions"][top]["instances"][path.split(".")[1]]
    require(all(site["pins"][k]["references"] == [k] for k in INPUTS), "E_WIRING", path)
    require([(b["instance"], b["root_port"]) for b in timing["clock_bindings"]] ==
            [(path, "clk")], "E_CLOCK", path)
    defs = mapping["definitions"]
    start = defs[leaf]["v"]["line"] - 1
    stop = defs[top]["v"]["line"] - 1
    lines = source.splitlines(keepends=True)
    require(start == 0 and lines[start].startswith(f"module {leaf}(") and
            lines[stop-1].strip() == "endmodule" and lines[stop].startswith(f"module {top}("),
            "E_RTL_RANGE", path)
    wrapper = render(leaf, reg)
    bound = wrapper + "".join(lines[stop:])
    return bound, dict(path=path+".physical", cell=reg["cell"], logical=leaf,
                       source=defs[top]["source"], call=site["source"], rtl_line=2,
                       inputs=reg["inputs"], outputs=reg["outputs"])


def estimate(target):
    arcs = target.device.config.get("arcs_ps", {})
    require(set(arcs) <= set(ARCS) and all(type(v) is int and v >= 0 for v in arcs.values()),
            "E_ARC", target.device.name)
    missing = [key for key in ARCS if key not in arcs]
    # Two partial register-to-register budgets. Never impute wire delay.
    subtotal = {pin: arcs["clk_q"] + arcs[pin] for pin in ("setup_data", "setup_enable")
                if "clk_q" in arcs and pin in arcs}
    return dict(level="L1", status="incomplete" if missing else "covered",
                arcs_ps=arcs, missing=missing, cell_only_subtotal_ps=subtotal, sta="not_run")
