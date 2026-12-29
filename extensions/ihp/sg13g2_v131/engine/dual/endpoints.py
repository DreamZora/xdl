"""Classify top-level data pins before enumerating physical paths.

An integer net is never evidence for a constant. X and Z remain errors.
Only local structural wiring and single-domain reset invariants are proved.
"""
from collections import Counter

from ..timing import require
from . import inventory


def trace(unit, index, bit, removed):
    """Follow one bit through aliases, slices and concatenations, without algebraic folding."""
    nodes, signals = unit["nodes"], unit["signals"]
    evidence, seen = [], set()
    while index not in seen:
        seen.add(index)
        node = nodes[index]
        op, args = node["op"], node["args"]
        require(node["id"] == index and 0 <= bit < node["width"], "E_IR", f"node {index} bit {bit}")
        evidence.append([index, bit])
        if op == "const":
            value = node["value"]
            require(type(value) is int and 0 <= value < 1 << node["width"], "E_IR", f"constant at {index}")
            return dict(value=(value >> bit) & 1, nodes=evidence, valid_from="always")
        if op in ("bit_at", "slice"):
            index, = args
            bit += node["low"]
        elif op == "cat":
            high, low = args
            width = nodes[low]["width"]
            if bit < width:
                index = low
            else:
                index, bit = high, bit-width
        elif op == "ref":
            name = node["signal"]
            row = signals[name]
            key = f"{unit['module']}.{name}[{bit}]"
            if row["role"] == "wire":
                index = row["bind"]
            elif key in removed:
                return dict(value=removed[key]["value"], nodes=evidence, valid_from="after_reset", register=key)
            else:
                return None
        else:
            return None
    raise ValueError("E_IR: cyclic alias in constant proof")


def input_use(unit):
    """Follow bit selections backwards. Unsupported operations conservatively use all operands."""
    nodes = unit["nodes"]
    pending = []
    used, visited = Counter(), Counter()

    def full(index):
        pending.append((index, (1 << nodes[index]["width"])-1))

    for signal in unit["signals"].values():
        for key in ("drive", "next", "reset_value"):
            if signal.get(key) is not None:
                full(signal[key])
    for instance in unit.get("instances", {}).values():
        for index in instance["inputs"].values():
            full(index)
    while pending:
        index, bits = pending.pop()
        bits &= ~visited[index]
        if not bits:
            continue
        visited[index] |= bits
        node = nodes[index]
        op, args = node["op"], node["args"]
        if op == "ref":
            field = unit["signals"][node["signal"]]
            if field["role"] == "wire":
                pending.append((field["bind"], bits))
            elif field["role"] == "input":
                used[node["signal"]] |= bits
        elif op in ("bit_at", "slice"):
            pending.append((args[0], bits << node["low"]))
        elif op == "cat":
            high, low = args
            width = nodes[low]["width"]
            pending.extend([(low, bits & ((1 << width)-1)), (high, bits >> width)])
        else:
            for arg in args:
                full(arg)
    return used


def removed_registers(module, unit, ports):
    """No register may vanish merely because its mapped net name is absent."""
    removed = {}
    for name, signal in unit["signals"].items():
        if signal["role"] != "register":
            continue
        net = module["netnames"].get(name)
        require(net and len(net["bits"]) == signal["width"], "E_STATE", f"missing state {name}")
        for i, physical in enumerate(net["bits"]):
            if type(physical) is int:
                continue
            key = f"{unit['module']}.{name}[{i}]"
            domain = unit["domains"][signal["domain"]]
            reset = domain["reset"]
            require(physical in ("0", "1") and reset and reset["mode"] == "sync"
                    and domain["edge"] == "rising" and "reset_value" in signal and "next" in signal
                    and reset["signal"] in ports and ports[reset["signal"]]["reset"]
                    and ports[reset["signal"]]["clock"] == domain["clock"],
                    "E_STATE", f"{key}: unknown or missing reset")
            proof = {k: trace(unit, signal[k], i, {}) for k in ("reset_value", "next")}
            require(all(p and str(p["value"]) == physical for p in proof.values()),
                    "E_STATE", f"{key}: reset or next does not match physical constant")
            removed[key] = dict(clock=domain["clock"], bit=i, reset=reset["signal"],
                                active_high=reset["active_high"], valid_from="after_reset",
                                initial="unknown", value=int(physical), proof=proof)
    return removed


def classify(module, unit, ports, removed):
    records = {}
    signals = unit["signals"]
    external = {k: v for k, v in signals.items() if v["role"] in ("input", "output")}
    require(external.keys() == module["ports"].keys(), "E_PORT", "missing or extra port")
    references = input_use(unit)
    connections = {bit for c in module["cells"].values() for pins in c["connections"].values() for bit in pins}
    connections.update(bit for p in module["ports"].values() if p["direction"] == "output" for bit in p["bits"])
    inputs = set()
    for name, field in external.items():
        port = module["ports"][name]
        bits, role = port["bits"], field["role"]
        require(len(bits) == field["width"] and port["direction"] == role, "E_PORT", name)
        for i, net in enumerate(bits):
            label = name if len(bits) == 1 else f"{name}[{i}]"
            if role == "input":
                require(type(net) is int and net not in inputs, "E_PORT", f"{label}: aliased or missing input")
                inputs.add(net)
            if field["port_role"] == "clock":
                continue
            row = ports[label]
            clock = row["clock"]
            if field["domain"] is not None:
                require(unit["domains"][field["domain"]]["clock"] == clock, "E_BUDGET", f"{label}: wrong clock")
            item = dict(bit=i, direction=role, clock=clock, status="timed", valid_from="always",
                        value=None, proof=dict(net=net))
            if role == "output":
                proved = trace(unit, field["drive"], i, removed)
                if proved:
                    require(str(proved["value"]) == net, "E_PORT", f"{label}: wrong constant")
                    if "register" in proved:
                        require(removed[proved["register"]]["clock"] == clock, "E_CLOCK", label)
                    item.update(status="constant", valid_from=proved["valid_from"], value=proved["value"],
                                proof=dict(net=net, **proved))
                else:
                    require(type(net) is int, "E_PORT", f"{label}: missing dynamic driver")
            elif net not in connections:
                require(not row["reset"] and field["port_role"] == "data" and not references[name] & (1 << i),
                        "E_PATH", f"{label}: lost input fanout")
                item.update(status="unused", valid_from="not_connected",
                            proof=dict(net=net, ir_live_uses=0, physical_connections=0))
            records[label] = item
    require(records.keys() == ports.keys(), "E_PORT", "unclassified ports")
    return records


def inspect(module, meta, graph, clocks, chains, ports):
    unit = graph.get("definitions", {meta["top"]: graph})[meta["top"]]
    removed = removed_registers(module, unit, ports)
    records = classify(module, unit, ports, removed)
    inactive = {k for k, row in records.items() if row["status"] != "timed"}
    details = inventory.inspect(module, meta, graph, clocks, chains, ports, inactive, removed)
    dynamic = {pin for pair in details["pairs"] for pin in pair if "/" not in pin}
    require(dynamic == records.keys() - inactive, "E_PATH", "wrong timed port coverage")
    counts = Counter(dict.fromkeys(("timed", "constant", "unused", "missing"), 0))
    counts.update(row["status"] for row in records.values())
    return details, dict(ports=records, removed_registers=removed, counts=dict(counts))
