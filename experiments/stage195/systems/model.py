"""Independent reader and endpoint checker for the fixed 20-FF crossbar."""
from collections import Counter
from fractions import Fraction
from graphlib import TopologicalSorter
import json

from experiments.stage175.native.verify import require


class Image:
    def __init__(self, image, width):
        # LSB-first. A source is an input (0..3), FF (4..23) or table
        # (24..135). A destination is an output, D pin or table pin.
        require(len(image) == 8573, ("wrong image length", len(image)))
        b = [(byte >> bit) & 1 for byte in image for bit in range(8)]
        self.width = width
        self.ff = [i for i in range(20) if b[i]]
        require(b[:20] == b[20:40] and len(self.ff) == width + 2, "state/clock coverage")
        self.tables = {}
        for i in range(112):
            base = 40 + 17 * i
            table = b[base + 1:base + 17]
            if b[base]:
                self.tables[i] = table
            else:
                require(not any(table), ("inactive table programmed", i))
        self.routes = {}
        for n, active in enumerate(b[1944:]):
            if active:
                source, sink = divmod(n, 490)
                require(sink not in self.routes, ("shorted sink", sink))
                self.routes[sink] = source

        outputs = set(range(3 + width))
        registers = {22 + i for i in self.ff}
        allowed = outputs | registers | {42 + 4*i + pin for i in self.tables for pin in range(4)}
        require(outputs | registers <= self.routes.keys() <= allowed, "unconnected or unused sink")
        live = set(range(4)) | {4 + i for i in self.ff} | {24 + i for i in self.tables}
        require(set(self.routes.values()) == live, "inactive or unused source")
        self.inputs = {}
        graph = TopologicalSorter()
        for i, table in self.tables.items():
            pins = self.inputs[i] = {}
            for pin in range(4):
                sink = 42 + 4*i + pin
                if sink in self.routes:
                    pins[pin] = sink
                else:
                    require(all(row == table[k ^ (1 << pin)] for k, row in enumerate(table)),
                            ("floating address bit", i, pin))
            graph.add(i, *(self.routes[s] - 24 for s in pins.values() if self.routes[s] >= 24))
        self.order = list(graph.static_order())

    def evaluate(self, pins, state):
        values = dict(enumerate(pins))
        values.update(state)
        for i in self.order:
            addr = sum(values[self.routes[sink]] << pin for pin, sink in self.inputs[i].items())
            values[24 + i] = self.tables[i][addr]
        outputs = [values[self.routes[k]] for k in range(3 + self.width)]
        total = sum(v << bit for bit, v in enumerate(outputs[3:]))
        return [*outputs[:3], total], {4 + i: values[self.routes[22 + i]] for i in self.ff}

    def replay(self, events):
        for initial in (0, 1):
            state = {4 + i: initial for i in self.ff}
            for event in events:
                before, state = self.evaluate(event["pins"], state)
                after, _ = self.evaluate(event["pins"], state)
                for phase, got in (("before", before), ("after", after)):
                    want = event[phase]
                    if want is not None:
                        require(got == want, (initial, event["cycle"], phase, want, got))

    def margins(self):
        # Propagate intervals separately for every input and the clock
        # launch group. Clock insertion is 8..12 + 2..6 ps at each FF.
        arrivals = {i: {i: (60, 120)} for i in range(4)}
        arrivals.update({4 + i: {"clk": (20, 118)} for i in self.ff})

        def wire(sink):
            source = self.routes[sink]
            latest = 800 + 100 * (abs(source - sink) % 13)
            for group, (a, b) in arrivals[source].items():
                yield group, a + 20, b + latest

        for i in self.order:
            window = arrivals[24 + i] = {}
            for pin, sink in self.inputs[i].items():
                delay = (4400, 2100, 1800, 500)[pin]
                for group, early, late in wire(sink):
                    lo, hi = window.get(group, (early + 20, late + delay))
                    window[group] = min(lo, early + 20), max(hi, late + delay)

        for i in self.ff:
            yield 22 + i, "pulse_high", 49972
            yield 22 + i, "pulse_low", 49962
            for _, early, late in wire(22 + i):
                yield 22 + i, "setup", 100000 + 10 - late - 12
                yield 22 + i, "hold", early - 5 - 18
        for i in range(self.width + 3):
            for _, early, late in wire(i):
                yield i, "setup", 100000 - late - 20 - 100
                yield i, "hold", early + 10


def check_layout(decoded, pins, cells, layout):
    # Only now bind the independently decoded wires to logical instance names.
    names = {}
    nets = {}
    loads = {}
    sites = layout["sites"]
    require(len(set(sites)) == len(sites), "shared exclusive site")
    for cell, site in zip(cells, sites, strict=True):
        role = cell["kind"]
        label = cell["name"]
        ports = cell["inputs"]
        if role == "dff":
            index = site - 27
            require(index in decoded.ff, label)
            names[22 + index] = label
            loads[22 + index] = ports["D"]
            nets[cell["outputs"]["Q"]] = 4 + index
        elif role == "lut":
            index = site - 47
            require(decoded.tables[index] == cell["params"], label)
            for pin, net in ports.items():
                loads[42 + 4*index + int(pin[1:])] = net
            nets[cell["outputs"]["O"]] = 24 + index
        elif role == "output":
            require(pins[label] == f"out{site-5}", label)
            names[site - 5] = label
            loads[site - 5] = ports["I"]
        elif role == "input":
            require(pins[label] == f"in{site-1}", label)
            nets[cell["outputs"]["O"]] = site - 1
        else:
            require(role == "clock" and site == 0 and label == "clk", cell)
            clock = cell["outputs"]["O"]
    require(all(c["inputs"]["CLK"] == clock for c in cells if c["kind"] == "dff"), "wrong clock")
    require(decoded.routes == {dest: nets[net] for dest, net in loads.items()}, "netlist differs")
    hops = Counter((1 + nets[net], dest, net) for dest, net in loads.items())
    hops.update((0, i, clock) for i in decoded.ff)
    actual = Counter((source, edge, int(net)) for net, path in layout["routes"].items()
                     for source, edge in path)
    require(hops == actual, "layout differs from image")
    return names


def check_timing(decoded, report, names):
    checks = report["timing_analysis"]["scenarios"]
    require(checks["status"] == "met" and checks["missing"] == 0, "incomplete timing")
    measured = Counter()
    for row in checks["corners"]["grid"]["checks"]:
        require(row["clock"] == "clk" and not row["missing"], row)
        measured[row["endpoint"], row["check"], Fraction(row["slack_ps"])] += 1
    expected = Counter((names[dest], check, ps) for dest, check, ps in decoded.margins())
    require(expected == measured, ("timing mismatch", expected - measured, measured - expected))
    worst = {}
    for endpoint, check, ps in expected:
        require(ps >= 0, (endpoint, check, ps))
        key = endpoint, check
        worst[key] = min(worst.get(key, ps), ps)
    return worst


def check_selection(opt, report, layout, pools, margins):
    selected = report["optimization"]
    require(selected["opt"] == opt and selected["source"] == "cli", opt)
    require(selected["available"] == {"registers": 20, "tables": 112}, selected["available"])
    choices = [r for r in selected["candidates"] if not r["rejected"]]
    require(choices, "no eligible choices")
    winner, = (c for c in choices if c["key"] == selected["winner"])
    mapping, sites, routes = json.loads(winner["key"])
    declarations = report["device_bindings"]["sites"]

    # The key for a named device carries switch identities. Derive these
    # from the independently checked image addresses, not the binding table.
    def switch(source, index):
        bit = 20 + index if source == 0 else 1944 + (source - 1) * 490 + index
        return f"s{bit}"

    expected = sorted([int(net), sorted(switch(*edge) for edge in path)]
                      for net, path in layout["routes"].items())
    require(mapping == report["mapping"] and sites == [declarations[k]["name"] for k in layout["sites"]]
            and routes == expected,
            "winner and published layout differ")
    actual = {}
    for key, slack in winner["slack_ps"].items():
        corner, clk, name, pin, check, launch, capture = json.loads(key)
        require(corner == "grid" and clk == "clk" and launch == (check != "pulse_low")
                and capture == (check != "pulse_high"), key)
        actual[name, check] = Fraction(slack)
    require(winner["occupied"] == pools and actual == margins, "winner differs from readback")
    u = [Fraction(pools["registers"], 20), Fraction(pools["tables"], 112)]
    area = (max(u) + sum(u) / 2) / 2
    timing = max(1 - Fraction(ps, 100000 if kind == "setup" else 10)
                 for (_, kind), ps in margins.items())
    require(Fraction(winner["area"]) == area and Fraction(winner["timing"]) == timing, winner["key"])

    def rank(candidate):
        a, t = Fraction(candidate["area"]), Fraction(candidate["timing"])
        score = {
            "area-3": (a, t), "area-2": (4*a + t,), "area-1": (2*a + t,),
            "balanced-1": (a + t,), "balanced-2": (a*a + t*t,), "balanced-3": (max(a, t), a + t),
            "timing-1": (a + 2*t,), "timing-2": (a + 4*t,), "timing-3": (t, a),
        }[opt]
        require(tuple(map(Fraction, candidate["score"])) == score, candidate["key"])
        return score, max(a, t), a + t, Fraction(candidate["peak"]), candidate["key"]

    require(winner == min(choices, key=rank), "suboptimal winner among reported scores")
    return dict(eligible=len(choices), candidates=len(selected["candidates"]),
                area=str(area), timing=str(timing), decisive=selected["decided_by"])


def audit(row, width, events, opt):
    chip = row / "chip"
    decoded = Image((chip / "image.bit").read_bytes(), width)
    decoded.replay(events)
    # The producer's data is only for cross-checking its own assertions.
    cells = json.loads((chip / "circuit.json").read_bytes())["cells"]
    layout = json.loads((chip / "layout.json").read_bytes())
    pins = json.loads((row / "input/pins.json").read_bytes())["pins"]
    report = json.loads((chip / "report.json").read_bytes())
    names = check_layout(decoded, pins, cells, layout)
    margins = check_timing(decoded, report, names)
    pools = dict(registers=len(decoded.ff), tables=len(decoded.tables))
    selection = check_selection(opt, report, layout, pools, margins) if opt else None
    worst = {kind: min(ps for (_, key), ps in margins.items() if key == kind)
             for kind in ("setup", "hold", "pulse_high", "pulse_low")}
    limiting = {kind: [name for (name, key), ps in margins.items() if key == kind and ps == value]
                for kind, value in worst.items()}
    return dict(limiting=limiting, pools=pools, register_pressure=f"{5 * len(decoded.ff)}%", worst_ps=worst,
                selection=selection, signoff="synthetic_grid", mapping=report["mapping"])
