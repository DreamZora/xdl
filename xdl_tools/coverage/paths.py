"""Start from routed output bits, never from the subset present in the report."""
from . import number, require


def subset(got, want):
    return all(got.get(k) == v for k, v in want.items())


def one(bits):
    require(len(bits) == 1 and type(bits[0]) is int, "expected a connected scalar net")
    return bits[0]


def endpoints(spec, mapped, route):
    cells = route["cells"]
    outputs = {}
    for name, cell in cells.items():
        for port, signals in cell["connections"].items():
            if cell["port_directions"][port] in ("output", "inout"):
                for bit in signals:
                    if type(bit) is int:
                        outputs.setdefault(bit, []).append((name, port))
    for module in (mapped, route):
        port = module["ports"][spec["port"]]
        require(port["direction"] == "output" and len(port["bits"]) == spec["width"],
                "invalid output selection")
    cap = spec["capture"]
    clock = one(route["netnames"][spec["clock"]]["bits"])
    selected = {}
    for index, bit in enumerate(route["ports"][spec["port"]]["bits"]):
        for step in [*spec["through"], cap]:
            require(type(bit) is int and len(outputs.get(bit, [])) == 1,
                    f"missing or ambiguous output driver at {index}")
            name, pin = outputs[bit][0]
            cell = cells[name]
            require(cell["type"] == step["type"] and pin == step["output"],
                    f"unexpected {name}.{pin} at {index}")
            if "input" in step:
                bit = one(cell["connections"][step["input"]])
        pins = cell["connections"]
        require(name not in selected and subset(cell["parameters"], cap["parameters"])
                and one(pins[cap["clock"]]) == clock, f"unexpected capture register {name}")
        ports = {p: one(pins[p]) for p in cap["data"] if pins.get(p)}
        require(ports and all(cell["port_directions"][p] == "input" for p in ports),
                f"no capture data at {name}")
        selected[name] = ports
    return selected


def timing(spec, mapped, route, report):
    settings = route["settings"]
    require(subset(settings, spec["settings"]) and int(settings["route"], 2) == 1,
            "wrong target or incomplete routing")
    clock = spec["clock"]
    event = spec["edge"]+" "+clock
    selected = endpoints(spec, mapped, route)
    pins = {(name, p) for name, ports in selected.items() for p in ports}
    observed = set()
    for net in report.get("detailed_net_timings", []):
        for endpoint in net["endpoints"]:
            key = (endpoint["cell"], endpoint["port"])
            if key not in pins or net["event"] != event or endpoint["event"] != event:
                continue
            driver = route["cells"][net["driver"]]
            name, port = key
            require(driver["port_directions"][net["port"]] in ("output", "inout")
                    and one(driver["connections"][net["port"]]) == selected[name][port],
                    f"wrong driver at {name}.{port}")
            low, high = endpoint["delay"]
            require(0 <= number(low) <= number(high), "invalid endpoint delay")
            require(key not in observed, f"duplicate endpoint {name}.{port}")
            observed.add(key)

    missing = sorted(pins-observed)
    result = dict(event=event, frequency_hz=spec["frequency_hz"], registers=len(selected),
                  registers_with_paths=len({name for name, _ in observed}),
                  required_pins=len(pins), measured_pins=len(observed),
                  missing=[dict(cell=cell, port=port) for cell, port in missing])
    freq = report.get("fmax", {}).get(clock)
    critical = [p["path"] for p in report.get("critical_paths", [])
                if p["from"] == p["to"] == event]
    if (float(settings["target_freq"]) != spec["frequency_hz"]
            or (freq is not None and number(freq["constraint"])*1e6 != spec["frequency_hz"])):
        return dict(result, status="wrong_frequency")
    if not freq or not critical:
        return dict(result, status="uncovered" if not observed else "incomplete")
    require(len(critical) == 1 and critical[0], "missing or ambiguous critical path")
    path = critical[0]
    require(path[0]["type"] == "clk-to-q" and path[-1]["type"] == "setup"
            and all(a["to"] == b["from"] for a, b in zip(path, path[1:])),
            "disconnected critical path")
    for segment in path:
        a, b = segment["from"], segment["to"]
        wires = [one(route["cells"][end["cell"]]["connections"][end["port"]]) for end in (a, b)]
        if segment["type"] == "routing":
            require(wires[0] == wires[1], "critical path does not follow routed nets")
        else:
            require(segment["type"] in ("clk-to-q", "logic", "setup") and a["cell"] == b["cell"],
                    "unsupported critical path segment")
        require(number(segment["delay"]) >= 0, "unsupported negative path segment")
    delay = sum(round(s["delay"] * 1000) for s in path)
    mhz = number(freq["achieved"])
    require(delay > 0 and mhz > 0 and abs(delay - 1e6/mhz) < 1, "critical path sum mismatch")
    slack = 1e12/spec["frequency_hz"] - delay
    result.update(critical_ps=delay, slack_ps=round(slack, 3), achieved_mhz=round(mhz, 6),
                  critical_start=path[0]["from"]["cell"], critical_end=path[-1]["to"]["cell"])
    if missing:
        return dict(result, status="incomplete")
    return dict(result, status="met" if slack >= 0 else "violated")
