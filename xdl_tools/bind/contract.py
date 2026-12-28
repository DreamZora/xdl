"""Match an opt-in leaf against the compiler's *elaborated* graph."""
from .schema import require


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


def register(block, binding, registers):
    b, signals, nodes = binding["behavior"], block["signals"], block["nodes"]
    width = binding["inputs"][b["data"]]
    check(len(registers) == 1 and binding["state_bits"] == width and binding["latency"] == 1,
          "expected one register matching state_bits and latency 1")
    name, = registers
    stored = signals[name]
    check(stored["width"] == width and len(block["domains"]) == 1, "state width or domain count")
    domain = block["domains"][stored["domain"]]
    check(domain["clock"] == b["clock"] and domain["edge"] == b["edge"], "clock or edge")
    check(domain["reset"] == {
        "mode": "sync", "signal": b["reset"], "active_high": b["polarity"] == "high",
        "priority": "before_update", "release_stages": 0,
    }, "expected synchronous reset with declared polarity and reset priority")
    # reset_value, next and drive are node indices, including when the initializer is 0.
    check("reset_value" in stored, "missing reset value")
    init = nodes[stored["reset_value"]]
    check(init["op"] == "const" and init["value"] == b["reset_value"], "wrong reset value")

    def ref(index):
        term = nodes[index]
        return term.get("signal") if term["op"] == "ref" else None

    check(ref(signals[b["output"]]["drive"]) == name, "output must be the register value")
    if "enable" in b:
        update = nodes[stored["next"]]
        check(update["op"] == "mux" and list(map(ref, update["args"])) == [b["enable"], b["data"], name],
              "expected active-high enable, new data and old-state hold")
    else:
        check(ref(stored["next"]) == b["data"], "expected unconditional data update")


def contract(block, mapping, binding):
    check(block["format"] == "xdl-ir-v1" and all(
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
    if b["kind"] == "register":
        register(block, binding, states)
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
