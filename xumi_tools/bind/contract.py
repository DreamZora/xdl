"""Match an opt-in leaf against the compiler's *elaborated* graph."""
from ..ir import MODULE_FORMATS
from .schema import lanes, require


def check(ok, what):
    require(ok, what, "E_CONTRACT")


def dependencies(block, node):
    result, seen, todo = set(), set(), [node]
    while todo:
        index = todo.pop()
        if index in seen:
            continue
        seen.add(index)
        term = block["nodes"][index]
        if term["op"] == "ref":
            name = term["signal"]
            signal = block["signals"][name]
            if signal["role"] == "wire":
                todo.append(signal["bind"])
            else:
                result.add(name)
        todo.extend(term["args"])
    return result


def check_stages(block, binding, registers):
    b, signals, nodes = binding["behavior"], block["signals"], block["nodes"]
    depth = binding["latency"]
    outputs = binding["outputs"]
    if b["kind"] == "register":
        check(depth == 1, "expected register latency 1")
    check(len(registers) == depth * len(outputs) and binding["state_bits"] == depth * sum(outputs.values()),
          "state count, state bits or latency mismatch")
    check(len(block["domains"]) == 1, "expected a single register domain")
    (domain_name, domain), = block["domains"].items()
    check(domain["clock"] == b["clock"] and domain["edge"] == b["edge"], "clock or edge")
    check(domain["reset"] == {
        "mode": "sync", "signal": b["reset"], "active_high": b["polarity"] == "high",
        "priority": "before_update", "release_stages": 0,
    }, "expected synchronous reset with declared polarity and reset priority")

    def ref(index):
        term = nodes[index]
        return term.get("signal") if term["op"] == "ref" else None

    # Walk backwards from each output. A register may serve exactly one
    # stage, even if two ports have identical widths and reset values.
    remaining = set(registers)
    for output, lane in lanes(b).items():
        name = ref(signals[output]["drive"])
        for level in range(depth, 0, -1):
            where = f"{output} stage {level}"
            check(name in remaining, f"{where}: expected distinct register, got {name}")
            remaining.remove(name)
            stored = signals[name]
            check(stored["domain"] == domain_name and stored["width"] == outputs[output],
                  f"{where}: wrong domain or width")
            check("reset_value" in stored, f"{where}: missing reset value")
            init = nodes[stored["reset_value"]]
            check(init["op"] == "const" and init["value"] == lane["reset_value"],
                  f"{where}: wrong reset value")
            if "enable" in b:
                update = nodes[stored["next"]]
                check(update["op"] == "mux" and len(update["args"]) == 3,
                      f"{where}: expected enable mux")
                control, previous, hold = map(ref, update["args"])
                check(control == b["enable"] and hold == name, f"{where}: wrong enable or hold")
                name = previous
            else:
                name = ref(stored["next"])
        check(name == lane["data"], f"{output}: expected input {lane['data']}, got {name}")


def contract(block, mapping, binding):
    check(block["format"] in MODULE_FORMATS and all(
        block[k] == mapping[k] for k in ("source", "module", "parameters", "at")), "IR and map disagree")
    check(not any(block.get(k) for k in ("instances", "memories", "sync_level", "latch"))
          and not mapping["instances"], "expected a leaf without storage macros or latches")
    signals = block["signals"]
    check(all(s["role"] in ("register", "input", "output", "wire") for s in signals.values()),
          "unsupported state or port kind")
    b = binding["behavior"]
    ports = {}
    for direction in ("input", "output"):
        widths = {k: s["width"] for k, s in signals.items() if s["role"] == direction}
        check(widths == binding[direction+"s"], f"wrong {direction} ports or widths, IR has {widths}")
        for name, width in widths.items():
            role = "clock" if name == b.get("clock") else "reset" if name == b.get("reset") else "data"
            s, pin = signals[name], mapping["signals"][name]
            check(s["bits"] == {"low": 0, "high": width - 1} and pin["lsb"] == 0 and pin["msb"] == width-1,
                  f"{name}: unexpected bit order")
            check(s["port_role"] == pin["usage"] == role and pin["role"] == direction,
                  f"{name}: expected {role} {direction}")
            ports[name] = pin["v"]["name"]
    check("physical" not in ports.values(), "reserved physical instance name conflicts with a port")
    states = [k for k, s in signals.items() if s["role"] == "register"]
    if b["kind"] in ("register", "pipeline"):
        check_stages(block, binding, states)
    else:
        check(not block["domains"] and not states and not binding["state_bits"] and not binding["latency"],
              "combinational leaf requires zero state_bits, zero latency and no clock")
        for output, names in b["dependencies"].items():
            actual = dependencies(block, signals[output]["drive"])
            check(actual == set(names), f"{output}: IR dependencies are {sorted(actual)}")
    return ports


def instance(path, definition, mapping, binding):
    """Keep both the logical call path and the actual emitted RTL hierarchy."""
    names = path.split(".")
    check(len(names) > 1, "root is not a library instance")
    current = names[0]
    parent = mapping["definitions"][mapping["paths"][current]]
    rtl = [parent["v"]["name"]]
    chain = []
    for name in names[1:]:
        call = parent["instances"][name]
        chain.append((parent, call))
        rtl.append(call["v"]["name"])
        current += "." + name
        check(call["definition"] == mapping["paths"][current], f"{current}: inconsistent instance")
        caller = parent["source"]
        parent = mapping["definitions"][call["definition"]]
    clocks = [c for c in mapping["timing"]["clock_bindings"] if c["instance"] == path]
    clock = binding["behavior"].get("clock")
    check(not clocks or [c["port"] for c in clocks] == [clock], f"{path}: clock mismatch")
    trace = None
    if clock:
        # L0 records clock_bindings only for constrained roots. Always follow
        # the actual input pins independently of any timing declaration.
        root = clock
        for ancestor, link in reversed(chain):
            refs = link["pins"][root]["references"]
            check(len(refs) == 1 and ancestor["signals"][refs[0]]["usage"] == "clock",
                  f"{path}: expected a direct clock connection")
            root = refs[0]
        if clocks:
            trace = clocks[0]
            check(trace["definition"] == definition and trace["root_port"] == root,
                  f"{path}: timing and actual clock disagree")
        else:
            check(root in mapping["timing"]["unconstrained_clocks"], f"{path}: missing clock status")
            trace = dict(instance=path, definition=definition, port=clock, root_port=root,
                         status="unconstrained", sources=[])
    for direction in ("input", "output"):
        check({k for k, pin in call["pins"].items() if pin["direction"] == direction}
              == binding[direction+"s"].keys(), f"{path}: missing {direction} connections")
    return {
        "definition": definition, "physical": ".".join([*rtl, "physical"]),
        "source": caller, "call": call["source"], "connections": call["pins"],
        "clock": trace,
    }
