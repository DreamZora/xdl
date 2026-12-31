"""Explicit, vendor-independent checks on one flattened Yosys mapping."""
from collections import Counter
import re

from ..coverage import decode, require, table, validate_model

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def contract(raw):
    plan = decode(raw)
    require(isinstance(plan, dict), "expected a replay contract")
    fields = "format top inputs outputs cells links clocks events warmup"
    table(plan, fields + (" model" if "model" in plan else ""), "replay contract")
    require(plan["format"] == "xumi-replay-v1", "unsupported replay format")
    require(isinstance(plan["top"], str) and NAME.fullmatch(plan["top"]), "invalid top")
    counts = plan["cells"]
    require(isinstance(counts, dict) and counts and all(k and type(v) is int and v > 0
            for k, v in counts.items()), "expected nonempty cell inventory")
    for key in ("inputs", "outputs"):
        ports = plan[key]
        require(isinstance(ports, dict) and ports and all(NAME.fullmatch(k)
                and type(w) is int and 0 < w <= 65536 for k, w in ports.items()), f"invalid {key}")
    require(not plan["inputs"].keys() & plan["outputs"].keys(), "duplicate port")
    clocks = plan["clocks"]
    require(isinstance(clocks, dict) and all(plan["inputs"].get(k) == 1
                and e in ("rising", "falling") for k, e in clocks.items()), "invalid clock declaration")
    require(type(plan["events"]) is int and type(plan["warmup"]) is int
            and 0 <= plan["warmup"] < plan["events"] <= 2**31-1, "invalid event coverage")
    require(isinstance(plan["links"], list), "expected links")
    if "model" in plan:
        validate_model(plan["model"])
    return plan


def endpoint(module, name):
    """Xumi ports and Yosys connections use positions numbered from the LSB."""
    parent, _, label = name.rpartition(".")
    match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_$]*)(?:\[(0|[1-9][0-9]*)\])?", label)
    require(match and not name.startswith("."), f"bad endpoint {name}")
    pin, index = match.groups()
    if parent:
        cell = module["cells"].get(parent)
        require(cell is not None and pin in cell["connections"], f"unknown pin {name}")
        bits = cell["connections"][pin]
    else:
        require(pin in module["ports"], f"unknown port {name}")
        bits = module["ports"][pin]["bits"]
    require(bits, f"unconnected pin {name}")
    if index is not None:
        require(int(index) < len(bits), f"invalid position {name}")
        bits = [bits[int(index)]]
    return (parent, pin), (int(index) if index else 0), bits


def inspect(plan, raw):
    mod = decode(raw)["modules"][plan["top"]]
    ports = mod["ports"]
    require(set(ports) == set(plan["inputs"]) | set(plan["outputs"]), "port inventory mismatch")
    for direction in ("input", "output"):
        for name, width in plan[direction+"s"].items():
            port = ports[name]
            require(port["direction"] == direction and len(port["bits"]) == width
                    and not port.get("offset") and not port.get("upto"), f"port mismatch: {name}")
    counts = Counter(c["type"] for c in mod["cells"].values())
    require(counts == plan["cells"], f"mapped cell inventory mismatch: {dict(counts)}")
    wrong, seen = [], set()
    for pair in plan["links"]:
        require(isinstance(pair, list) and len(pair) == 2 and all(isinstance(v, str) for v in pair),
                "expected two pin names")
        (p, i, lhs), (q, j, rhs) = (endpoint(mod, name) for name in pair)
        require(p != q and len(lhs) == len(rhs), f"invalid or unequal endpoints {pair}")
        for offset in range(len(lhs)):
            key = tuple(sorted(((p, i + offset), (q, j + offset))))
            require(key not in seen, f"duplicate link {pair}")
            seen.add(key)
        if lhs != rhs or any(type(bit) is not int for bit in lhs):
            wrong.append(pair)
    return dict(checked=len(plan["links"]), mismatches=wrong,
                status="failed" if wrong else "passed" if seen else "not_run")


def word(value, width, output, name):
    if type(value) is int and 0 <= value < (1 << width):
        return f"{value:0{width}b}"
    if output:
        if value is None:
            return "x" * width
        if isinstance(value, str) and len(value) == width and re.fullmatch("[01xz]+", value):
            return value
    raise ValueError(f"invalid {width}-bit value for {name}")


def pack(values, ports, output=False):
    require(isinstance(values, dict) and values.keys() == ports.keys(),
            "incomplete or unexpected " + ("outputs" if output else "inputs"))
    return "".join(word(values[k], w, output, k) for k, w in ports.items())


def prepare(plan, events, stimuli, oracle):
    count = 0
    clocks = {k: dict(edge=edge, checked=0) for k, edge in plan["clocks"].items()}
    data = plan["inputs"].keys() - clocks.keys()
    prior = None
    for count, line in enumerate(events, 1):
        try:
            row = decode(line)
            check = count > plan["warmup"]
            table(row, "inputs expect" if check else "inputs", "event")
            inputs = row["inputs"]
            print(pack(inputs, plan["inputs"]), file=stimuli)
            for name, clock in clocks.items():
                if inputs[name] == int(clock["edge"] == "rising"):
                    require(prior is not None, f"initial clock level must be inactive: {name}")
                    if prior[name] != inputs[name]:
                        require(all(prior[k] == inputs[k] for k in data),
                                f"data changed on active edge: {name}")
                        clock["checked"] += int(check)
            prior = inputs
            if check:
                print(pack(row["expect"], plan["outputs"], True), file=oracle)
        except ValueError as exc:
            raise ValueError(f"event {count}: {exc}") from exc
    require(count == plan["events"], f"expected {plan['events']} events, got {count}")
    for name, clock in clocks.items():
        require(clock["checked"], f"no checked edge: {name}")
    return clocks
