"""Read each location back from the source or separately exported RTL files."""
from hashlib import sha256
import re


def require(condition, context):
    if not condition:
        raise ValueError(context)


def token(lines, at):
    require(1 <= at["line"] <= len(lines), f"invalid location {at}")
    row = lines[at["line"] - 1]
    start, end = at["column"] - 1, at["end_column"] - 1
    require(0 <= start < end <= len(row), f"invalid location {at}")
    return row[start:end]


def declaration(name):
    """Static expansion appends one or more integer coordinates."""
    return re.sub(r"\$gen\$[0-9]+(?:\$[0-9]+)*$", "", name)


def signal_source(src, name, obj, nodes):
    word = token(src, obj["at"]).decode()
    local = name.split(".")[0]
    if local.startswith("xumi$"):
        require(obj["role"] == "wire" and "bind" in obj, name)
    # Inlined locals point into the body, but each result points at its call.
    while call := re.fullmatch(r"xumi\$fn\$(\w+)\$[0-9]+\$(.+)", local):
        local = call[1] if call[2] == "$result" else call[2]
    wire = re.fullmatch(r"xumi\$(\w+)\$[0-9]+", local)
    if not wire:
        require(word == declaration(local), name)
    elif wire[1] in ("array", "index", "in_range", "replacement", "signed_add", "signed_order"):
        # These temporary wires use the source span of the bound expression.
        require(obj["at"] == nodes[obj["bind"]]["at"], name)
    else:
        calls = {"repeat": ("repeat", "sar"), "sign": ("sar",),
                 "distance": ("shl", "shr", "sar"), "shl": ("shl",),
                 "shr": ("shr",), "sar": ("sar",)}
        require(word in calls.get(wire[1], ()), name)


def audit(folder, artifacts):
    mapping = artifacts["map"]
    require(mapping["format"] == "xumi-rtl-map-v1", "map version")
    require(mapping["timing"] == artifacts["timing"], "constraint snapshot")
    ir = artifacts["ir"]["definitions"]
    require(mapping["definitions"].keys() == ir.keys(), "definition inventory")
    for path, digest in mapping["sources"].items():
        require(sha256((folder / path).read_bytes()).hexdigest() == digest, path)
    for row in mapping["timing_files"]:
        path = row["file"]
        require(sha256((folder / path).read_bytes()).hexdigest() == row["sha256"], path)

    files, totals = {}, {}
    for target in ("sv", "v"):
        rtl = artifacts[target].encode()
        files[target] = rtl.splitlines()
        expected = dict(sha256=sha256(rtl).hexdigest(), lines=len(files[target]))
        require(mapping["outputs"][target] == expected, f"{target} contents")
        totals[target] = 0

    def check(item, expected, targets=("sv", "v")):
        for target in targets:
            at = item[target]
            word = token(files[target], at).decode()
            require(word == at["name"] and word in (expected, f"\\{expected} "),
                    f"{target}:{at} expected {expected}, got {word}")
            totals[target] += 1

    for symbol, unit in mapping["definitions"].items():
        graph = ir[symbol]
        src = (folder / unit["source"]).read_bytes().splitlines()
        require(token(src, unit["at"]).decode() == graph["module"], symbol)
        require(unit["parameters"] == graph["parameters"], symbol)
        check(unit, symbol)
        require(unit["signals"].keys() == graph["signals"].keys(), f"{symbol} inventory")
        for name, signal in unit["signals"].items():
            obj = graph["signals"][name]
            role = {"wire": "let", "register": "reg"}.get(obj["role"], obj["role"])
            require((signal["lsb"], signal["msb"], signal["role"], signal["source"])
                    == (0, obj["width"] - 1, role, obj["at"]), f"{symbol}.{name} type")
            signal_source(src, name, obj, graph["nodes"])
            check(signal, name.replace(".", "$"))
            for key in ("reset_value", "next", "drive", "bind"):
                if key not in obj:
                    continue
                driver = signal["drivers"]["reset" if key == "reset_value" else key]
                require(driver["source"] == graph["nodes"][obj[key]]["at"], name)
                for target, lines in files.items():
                    expr = token(lines, driver[target])
                    require(expr.strip() and b"//" not in expr, f"{symbol}.{name} {key}")
                    totals[target] += 1
        require(unit["instances"].keys() == graph.get("instances", {}).keys(), symbol)
        for name, call in unit["instances"].items():
            check(call, name)
            require(token(src, call["source"]).decode() == declaration(name), name)
            instance = graph["instances"][name]
            require(call["definition"] == instance["definition"], name)
            ports = set(instance["inputs"]) | set(instance["controls"]) | set(instance["outputs"])
            require(ports == call["pins"].keys(), f"{symbol}.{name} pins")
            for port, pin in call["pins"].items():
                check(pin, port)
                expected = declaration(name) if pin["direction"] == "output" else port
                require(token(src, pin["source"]).decode() == expected, f"{name}.{port}")
        for name, wire in unit["generated"].items():
            check(wire, name, ("v",))  # Both fixtures only need V width wires.
            token(src, wire["source"])
    return totals


def trace(mapping, step, swapped, budget):
    defs = mapping["definitions"]
    top = defs["TraceTop"]
    require(mapping["paths"] == {
        "TraceTop": "TraceTop", "TraceTop.left": "TraceLane$STEP$1",
        "TraceTop.right": f"TraceLane$STEP${step}"}, "specializations")
    for instance, data in (("left", "data_a"), ("right", "data_b")):
        pins = top["instances"][instance]["pins"]
        for port, signal in (("clk", "clk"), ("rst", "rst"), ("data", data)):
            require(pins[port]["references"] == [signal], f"{instance}.{port}")
        for port in ("value", "twin"):
            require(pins[port]["wire"] == f"{instance}.{port}", f"{instance}.{port}")
    drivers = dict(a="left.value", b="right.value", copy_a="left.twin", copy_b="right.twin")
    if swapped:
        drivers["a"], drivers["b"] = drivers["b"], drivers["a"]
    for name, ref in drivers.items():
        driver = top["signals"][name]["drivers"]["drive"]
        require(driver["references"] == [ref], f"{name} must read {ref}")

    timing = mapping["timing"]
    require(timing["scenario"] == "default" and len(timing["clocks"]) == 1
            and timing["clocks"][0]["period_ns"] == "10", "root clock")
    bindings = {b["instance"]: b for b in timing["clock_bindings"]}
    require(set(bindings) == {"TraceTop.left", "TraceTop.right"}
            and all(b["root_port"] == b["port"] == "clk" for b in bindings.values())
            and not bindings["TraceTop.left"]["sources"]
            and bindings["TraceTop.right"]["sources"][0]["file"] == "right.xumt", "clk pins")
    io = timing["io_budgets"]
    require(len(io) == 1 and io[0]["port"] == "data_a"
            and io[0]["max_ns"] == ("6/5" if budget else "11/10"), "board budget")


def core(mapping):
    top = mapping["definitions"]["Core32"]
    require(len(mapping["paths"]) == 6, "Core32 hierarchy")
    for name, role, width in [
        ("clk", "input", 1), ("req_valid", "output", 1), ("addr", "output", 32),
        ("pc", "output", 32), ("phase", "reg", 3), ("ip", "reg", 32), ("instruction", "reg", 32)
    ]:
        signal = top["signals"][name]
        require((signal["role"], signal["msb"], signal["lsb"]) == (role, width - 1, 0), name)
    for site, pin, net in (("dec", "insn", "instruction"), ("imm", "insn", "instruction"),
                           ("regs", "clk", "clk")):
        require(top["instances"][site]["pins"][pin]["references"] == [net], f"{site}.{pin}")
