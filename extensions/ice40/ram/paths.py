"""Walk HX1K packed LC/carry/GB and RAM timing paths in nextpnr 0.9 SDF.

Call arcs.verify on the same inputs first. Delays at the pads are unknown.
One maximum per physical launch/capture pair, no hold or skew sign-off.
"""
from collections import Counter, defaultdict
from decimal import Decimal
from graphlib import TopologicalSorter
from typing import NamedTuple

if __package__:
    from . import arcs
else:
    import arcs


# Expected integer ps in the pinned HX1K nextpnr export. These values
# authenticate neither a speed grade nor the physical CEN/SR defaults.
_LUT = {"I0": 448, "I1": 399, "I2": 378, "I3": 315}
_CHECK = {pin: ps + 20 for pin, ps in _LUT.items()} | {"CEN": 100, "SR": 100}
_GATE = {(pin, "O"): ps for pin, ps in _LUT.items()} | {
    ("CLK", "O"): 540, ("CIN", "COUT"): 126, ("I1", "COUT"): 259, ("I2", "COUT"): 231,
    ("USER_SIGNAL_TO_GLOBAL_BUFFER", "GLOBAL_BUFFER_OUTPUT"): 617,
}


def _check(ok, reason):
    if not ok:
        raise ValueError(f"E_RAM_PATH: {reason}")


def _add(mapping, key, value):
    _check(key not in mapping, f"duplicate {key}")
    mapping[key] = value


def _ps(field):
    value, = field
    parts = value.split(":")
    _check(len(parts) == 3 and len(set(parts)) == 1 and parts[0].isdigit(),
           f"expected single-valued integer ps, got {value}")
    return int(parts[0])


def _parse(cells, sdf):
    types = {name: c["type"] for name, c in cells.items()} | {"": "top"}
    wires, delays, checks = {}, {}, {}
    for _, kind, instance, *sections in arcs.sdf_tree(sdf):
        name = arcs.sdf_name(instance[1]) if len(instance) == 2 else ""
        _check(instance[:1] == ["INSTANCE"] and len(instance) <= 2 and name in types
               and kind == ["CELLTYPE", '"' + types[name] + '"'], f"bad cell {name}")
        del types[name]
        for section in sections:
            if section[0] == "DELAY":
                _, absolute = section
                _check(absolute[0] == "ABSOLUTE", f"bad delay section {name}")
                for op, a, b, rise, fall in absolute[1:]:
                    _check(rise == fall, f"asymmetric delay {name} {a} {b}")
                    if name:
                        _check(op == "IOPATH", f"bad cell delay {name}")
                        ps = _ps(rise)
                        if cells[name]["type"] != "ICESTORM_RAM":
                            _check(_GATE.get((a, b)) == ps, f"unexpected cell delay {name} {a} {b}")
                        _add(delays, (name, a, b), ps)
                    else:
                        _check(op == "INTERCONNECT", f"bad wire {a} {b}")
                        _add(wires, arcs.sdf_name(b), (arcs.sdf_name(a), _ps(rise)))
            else:
                _check(section[0] == "TIMINGCHECK", f"bad section {name}")
                for op, (edge, pin), (ref, clk), setup, hold in section[1:]:
                    _check(op == "SETUPHOLD" and ref == "posedge" and _ps(hold) == 0,
                           f"unsupported register check {name}/{pin}")
                    ps = _ps(setup)
                    if cells[name]["type"] != "ICESTORM_RAM":
                        _check(_CHECK.get(pin) == ps, f"unexpected setup {name}/{pin}")
                    _add(checks, (name, pin, clk, edge), ps)
    _check(not types, f"missing SDF cells {sorted(types)}")
    return wires, delays, checks


def _wiring(cells, wires):
    drivers, loads = {}, {}
    for name, cell in cells.items():
        for pin, bits in cell["connections"].items():
            if not bits or pin == "PACKAGE_PIN":
                continue
            physical = name + "/" + pin
            direction = cell["port_directions"][pin]
            _check(len(bits) == 1 and type(bits[0]) is int and direction in {"input", "output"},
                   f"bad scalar {physical}")
            if direction == "output":
                _add(drivers, bits[0], physical)
            else:
                _add(loads, physical, bits[0])
    _check(wires.keys() == loads.keys(), f"SDF wire endpoints differ {wires.keys() ^ loads.keys()}")
    for sink, net in loads.items():
        _check(wires[sink][0] == drivers.get(net), f"wire driver mismatch at {sink}")
    return set(drivers.values())


class _Terminal(NamedTuple):
    clock_pin: str | None = None
    port: str | None = None
    sdf_ps: int = 0
    model_ps: Decimal = Decimal(0)
    hold_ps: str | None = None
    constant: int | None = None


def _graph(module, sdf, model):
    cells = module["cells"]
    wires, delays, checks = _parse(cells, sdf)
    drivers = _wiring(cells, wires)
    ports = {}
    for name, port in module["ports"].items():
        bits = port["bits"]
        for bit, net in enumerate(bits):
            label = name if len(bits) == 1 else f"{name}[{bit}]"
            _add(ports, net, (label, port["direction"]))

    starts, ends, parents = {}, {}, defaultdict(dict)
    for dst, (src, ps) in wires.items():
        parents[dst][src] = ps

    for name, cell in sorted(cells.items()):
        kind, cfg = cell["type"], cell["parameters"]
        pins = {pin for pin, bits in cell["connections"].items() if bits}
        base = name + "/"

        def comb(a, b):
            parents[base+b][base+a] = delays.pop((name, a, b))

        def launch(pin, clock="CLK", timing=None):
            ps = delays.pop((name, clock, pin))
            estimate = Decimal(timing["clk_to_q_ps"][2] if timing else ps)
            starts[base+pin] = _Terminal(base+clock, None, ps, estimate)

        def capture(pin, clock="CLK", timing=None):
            rise, fall = (checks.pop((name, pin, clock, edge)) for edge in arcs.EDGES)
            _check(rise == fall, f"asymmetric setup {base}{pin}")
            estimate = Decimal(timing["setup_ps"][2] if timing else rise)
            hold = timing["hold_ps"][2] if timing else None
            ends[base+pin] = _Terminal(base+clock, None, rise, estimate, hold)

        if kind == "SB_IO":
            net, = cell["connections"]["PACKAGE_PIN"]
            label, direction = ports.pop(net)
            mode = int(cfg["PIN_TYPE"], 2)
            _check(cfg["NEG_TRIGGER"] == "0", f"unsupported IO clock {name}")
            if direction == "input" and mode == 1 and pins == {"D_IN_0", "PACKAGE_PIN"}:
                starts[base+"D_IN_0"] = _Terminal(port=label)
            elif direction == "output" and mode == 25 and pins == {"D_OUT_0", "PACKAGE_PIN"}:
                ends[base+"D_OUT_0"] = _Terminal(port=label)
            else:
                raise ValueError(f"E_RAM_PATH: unsupported IO mode or direction {name}")
        elif kind == "SB_GB":
            _check(pins == {"USER_SIGNAL_TO_GLOBAL_BUFFER", "GLOBAL_BUFFER_OUTPUT"},
                   f"bad global buffer {name}")
            comb("USER_SIGNAL_TO_GLOBAL_BUFFER", "GLOBAL_BUFFER_OUTPUT")
        elif kind == "ICESTORM_RAM":
            _check(name == model["instance"]
                   and pins == model["inputs"].keys() | model["outputs"].keys() | arcs.CLOCKS,
                   f"RAM model mismatch {name}")
            for pin, timing in model["inputs"].items():
                capture(pin, timing["clock"], timing)
            for pin, timing in model["outputs"].items():
                launch(pin, timing["clock"], timing)
        else:
            _check(kind == "ICESTORM_LC" and cfg["NEG_CLK"] == cfg["ASYNC_SR"] == "0"
                   and pins <= {"CLK", "CEN", "SR", "CIN", "COUT", "I0", "I1", "I2", "I3", "O"},
                   f"unsupported logic cell {name}")
            ff, carry = "CLK" in pins, "COUT" in pins
            _check(cfg["DFF_ENABLE"] == str(int(ff)) and cfg["CARRY_ENABLE"] == str(int(carry))
                   and ("CIN" not in pins or carry) and (ff or not {"CEN", "SR"} & pins),
                   f"inconsistent packing {name}")
            inputs = pins & {"I0", "I1", "I2", "I3"}
            # COUT is combinational even where a co-packed DFF cuts the LUT path.
            if carry:
                for pin in pins & {"I1", "I2", "CIN"}:
                    comb(pin, "COUT")
            if ff:
                launch("O")
                for pin in inputs | (pins & {"SR", "CEN"}):
                    capture(pin)
            elif pins == {"O"}:
                starts[base+"O"] = _Terminal(constant=int(cfg["LUT_INIT"], 2) & 1)
            elif "O" in pins:
                for pin in inputs:
                    comb(pin, "O")
    _check(not delays and not checks and not ports, "unconsumed arc, check or port")
    _check(drivers == starts.keys() | (parents.keys() - wires.keys()), "unclassified driver")
    clocks = {t.clock_pin for t in (*starts.values(), *ends.values()) if t.clock_pin}
    _check((ends.keys() | clocks) <= wires.keys(), "missing sink")
    return starts, ends, parents, clocks, wires


def _longest(starts, parents):
    # Retain one deterministic trace per reachable source, not all reconvergent walks.
    arrivals = {pin: {pin: (0, ())} for pin in starts}
    for dst in TopologicalSorter(parents).static_order():
        if dst in starts:
            _check(dst not in parents, f"multiple drivers {dst}")
            continue
        best = {}
        for src, ps in parents[dst].items():
            for start, (elapsed, trace) in arrivals[src].items():
                candidate = elapsed + ps, trace + ((dst, ps),)
                best[start] = max(best.get(start, candidate), candidate)
        _check(best, f"undriven pin {dst}")
        arrivals[dst] = best
    return arrivals


def _clock_routes(starts, clocks, arrivals, periods):
    routes, insertion = {}, {}
    for sink in sorted(clocks):
        (src, (delay, trace)), = arrivals[sink].items()
        clock = starts[src].port
        _check(clock in periods and len(trace) == 3
               and trace[1][0].endswith("/GLOBAL_BUFFER_OUTPUT"), f"invalid clock driver {sink}")
        _check(insertion.setdefault(clock, delay) == delay, f"unbalanced model clocks {clock}")
        routes[sink] = dict(clock=clock, start=src, delay_ps=delay, steps=trace)
    _check(periods.keys() == insertion.keys(), "unmatched primary clock periods")
    return routes


def _analyze(module, sdf, periods, model):
    starts, ends, parents, clocks, wires = _graph(module, sdf, model)
    arrivals = _longest(starts, parents)
    routes = _clock_routes(starts, clocks, arrivals, periods)
    paths, constants = [], []
    for end, sink in sorted(ends.items()):
        capture = routes[sink.clock_pin]["clock"] if sink.clock_pin else None
        for start, (ps, steps) in sorted(arrivals[end].items()):
            source = starts[start]
            if source.constant is not None:
                constants.append(dict(start=start, end=end, drive=source.constant, steps=steps))
                continue
            launch = routes[source.clock_pin]["clock"] if source.clock_pin else None
            _check(source.port not in periods, f"clock used as data {start}")
            raw = source.sdf_ps + ps + sink.sdf_ps
            estimate = source.model_ps + ps + sink.model_ps
            if launch is None or capture is None:
                kind = "bypass" if launch == capture else "input" if launch is None else "output"
            else:
                kind = "internal" if launch == capture else "cross"
            slack = periods[launch] - estimate if kind == "internal" else None
            paths.append(dict(start=start, end=end, kind=kind, launch=launch, capture=capture,
                              launch_pin=source.clock_pin, capture_pin=sink.clock_pin,
                              input_port=source.port, output_port=sink.port, steps=steps,
                              sdf_cq_ps=source.sdf_ps, sdf_check_ps=sink.sdf_ps, setup_ps=raw,
                              model_cq_ps=str(source.model_ps), model_check_ps=str(sink.model_ps),
                              model_ps=str(estimate), slack_ps=str(slack) if slack is not None else None,
                              control_estimate=end.endswith(("/SR", "/CEN")),
                              ram_hold_requirement_ps=sink.hold_ps, hold_slack_ps=None))
    used = {p["start"] for p in paths}
    _check(all(t.constant is not None or t.port in periods or pin in used
               for pin, t in starts.items()), "unobserved launch")
    per_clock = {}
    for clock, period in sorted(periods.items()):
        rows = [r for r in paths if r["kind"] == "internal" and r["launch"] == clock]
        per_clock[clock] = dict(
            count=len(rows), period_ps=str(period),
            sdf_max_ps=max((p["setup_ps"] for p in rows), default=None),
            model_max_ps=str(max(Decimal(p["model_ps"]) for p in rows)) if rows else None,
            min_slack_ps=str(min(Decimal(p["slack_ps"]) for p in rows)) if rows else None,
            negative=sum(Decimal(p["slack_ps"]) < 0 for p in rows))
    summary = dict(wires=len(wires), starts=len(starts), ends=len(ends), clock_pins=len(clocks),
                   constants=len(constants), pairs=len(paths), by_kind=dict(Counter(r["kind"] for r in paths)),
                   per_clock=per_clock, hold="unverified", pad_delay="unverified", skew="unverified",
                   control_estimates=sum(p["control_estimate"] for p in paths))
    return dict(paths=paths, constants=constants, clocks=routes, summary=summary)


def analyze(module, sdf, periods_ps, model):
    """Use arcs.verify output to replace RAM arcs only. Periods use top-level clock names."""
    try:
        periods = {port: Decimal(str(value)) for port, value in periods_ps.items()}
        _check(all(ps.is_finite() and ps > 0 for ps in periods.values()), "bad period")
        return _analyze(module, sdf, periods, model)
    except (KeyError, IndexError, TypeError, ArithmeticError, AttributeError) as error:
        raise ValueError(f"E_RAM_PATH: malformed or missing pin, arc or period {error}") from error


def _event(clock):
    return f"posedge {clock}$SB_IO_IN_$glb_clk" if clock else "<async>"


def _pin(row):
    return row["cell"] + "/" + row["port"]


def _segments(row):
    start, end = row["start"], row["end"]
    yield ("clk-to-q" if row["launch"] else "source", start, start, row["sdf_cq_ps"])
    prev = start
    for i, (pin, ps) in enumerate(row["steps"]):
        yield ("logic" if i % 2 else "routing", prev, pin, ps)
        prev = pin
    if row["capture"]:
        yield ("setup", end, end, row["sdf_check_ps"])


def verify_report(result, report):
    """Check original SDF critical paths and detailed maximum arrivals before RAM corrections."""
    groups, arrivals = defaultdict(list), defaultdict(dict)
    for row in result["paths"]:
        launch, capture = _event(row["launch"]), _event(row["capture"])
        groups[launch, capture].append(row)
        # nextpnr reports arrival from the launching global net, including
        # that last clock hop. A package input has no such launch latency.
        clock = row["launch_pin"]
        insertion = result["clocks"][clock]["steps"][-1][1] if clock else 0
        delay = row["setup_ps"] - row["sdf_check_ps"] + insertion
        src = row["steps"][-2][0] if len(row["steps"]) > 1 else row["start"]
        best = arrivals[src, row["end"], capture]
        best[launch] = max(delay, best.get(launch, 0))
    for item in report["critical_paths"]:
        key = item["from"], item["to"]
        candidates = groups.pop(key, [])
        actual = [(s["type"], _pin(s["from"]), _pin(s["to"]), round(1000*s["delay"]))
                  for s in item["path"]]
        _check(candidates and max(p["setup_ps"] for p in candidates) == sum(s[3] for s in actual)
               and any(list(_segments(p)) == actual for p in candidates), f"wrong critical path {key}")
    _check(not groups, f"missing critical paths {sorted(groups)}")
    # The report groups by physical driver and may repeat just one launch
    # label for mixed domains. Compare each multiset including multiplicity.
    expected = Counter((key, ps) for key, best in arrivals.items() for ps in best.values())
    measured = Counter()
    for net in report["detailed_net_timings"]:
        for endpoint in net["endpoints"]:
            key = net["driver"] + "/" + net["port"], _pin(endpoint), endpoint["event"]
            _check(net["event"] in arrivals.get(key, {}), f"wrong arrival domain {key}")
            measured[key, round(endpoint["delay"][1]*1000)] += 1
    _check(expected == measured, "detailed maximum arrivals differ")
    return dict(critical=len(report["critical_paths"]), endpoints=len(arrivals), arrivals=expected.total())
