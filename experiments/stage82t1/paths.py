"""Audit packed Capture paths against SDF, route reports and HX1K cell data."""
from collections import Counter, defaultdict
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
import json
import os
from pathlib import Path

from extensions.ice40.ram import arcs, paths
from .qualify import qualify

EDGES = {"sample_clk": "posedge", "log_clk": "negedge"}
SUFFIX = "$SB_IO_IN_$glb_clk"


def require(condition, why):
    if not condition:
        raise ValueError(f"Capture timing: {why}")


def graph(module, sdf, periods):
    """Validate polarities first. Use the single-edge graph only for delay arithmetic."""
    packed = deepcopy(module)
    cells = packed["cells"]
    checks = Counter()
    async_pins, polarities = set(), {}
    for name, cell in cells.items():
        if cell["type"] == "ICESTORM_LC":
            cfg = cell["parameters"]
            require(cfg["NEG_CLK"] in ("0", "1") and cfg["ASYNC_SR"] in ("0", "1"), name)
            if cell["connections"].get("CLK"):
                polarities[name+"/CLK"] = arcs.EDGES[int(cfg["NEG_CLK"])]
            if cfg["ASYNC_SR"] == "1":
                require(cell["connections"].get("SR"), f"missing asynchronous SR {name}")
                async_pins.add(name+"/SR")
            # A nextpnr carry-chain terminator can have its unused carry
            # flag set. The only electrically connected path is I3 -> O.
            if cfg["CARRY_ENABLE"] == "1" and not cell["connections"].get("COUT"):
                pins = {k for k, v in cell["connections"].items() if v}
                require(pins == {"I3", "O"} and cfg["LUT_INIT"] == "1"*8+"0"*8,
                        f"unexpected unterminated carry {name}")
                cfg["CARRY_ENABLE"] = "0"
        else:
            require(cell["type"] in ("SB_GB", "SB_IO"), "unsupported timing model")
    for _, _, instance, *sections in arcs.sdf_tree(sdf):
        for section in sections:
            if section[0] != "TIMINGCHECK":
                continue
            name = arcs.sdf_name(instance[1])
            for _, (_, pin), (edge, clock), *_ in section[1:]:
                require(clock == "CLK" and polarities.get(name+"/CLK") == edge,
                        f"SDF wrong clock edge {name}/{pin}")
                checks[edge] += 1
    require(set(checks) == set(EDGES.values()) and async_pins, "unobserved edge or reset")
    normalized = sdf.replace("(negedge CLK)", "(posedge CLK)")
    try:
        result, timing = walk(packed, normalized, periods)
    except KeyError as error:
        raise ValueError(f"missing pin, arc {error}") from error
    require(result["clocks"].keys() == polarities.keys(), "clock count mismatch")
    for pin, route in result["clocks"].items():
        require(polarities[pin] == EDGES[route["clock"]], f"wrong source clock {pin}")
        route["edge"] = polarities[pin]
    return result, async_pins, dict(checks), packed, timing


def verify(result, report, periods):
    # The stage 66 report checker names each domain with a posedge prefix.
    # Require the actual event on every occurrence before relabelling it.
    labels = {edge+" "+clock+SUFFIX: "posedge "+clock+SUFFIX for clock, edge in EDGES.items()}
    labels["<async>"] = "<async>"
    doc = deepcopy(report)
    for row in doc["critical_paths"]:
        for k in ("from", "to"):
            row[k] = labels[row[k]]
    for row in doc["detailed_net_timings"]:
        for item in (row, *row["endpoints"]):
            item["event"] = labels[item["event"]]
    require(set(doc["fmax"]) == {clock+SUFFIX for clock in periods}, "wrong Fmax domains")
    for clk, period in periods.items():
        entry = doc["fmax"][clk+SUFFIX]
        require(round(1e6/entry["constraint"]) == period, f"constraint changed for {clk}")
        require(round(1e6/entry["achieved"]) == result["summary"]["per_clock"][clk]["sdf_max_ps"],
                f"wrong Fmax for {clk}")
    return paths.verify_report(result, doc)


def library():
    path = Path(os.environ["XDL_ICE_ROOT"])/"share/fpga-icestorm/chipdb/timings_hx1k.txt"
    text = path.read_bytes()
    require(sha256(text).hexdigest() == arcs.DATABASE, "different HX1K timing database")
    rows = [line.split() for line in text.decode().split("CELL LogicCell40\n")[1].split("\nCELL ")[0].splitlines()
            if line.strip()]
    require("negedge:clk" not in {x for row in rows for x in row}, "review falling clock data")
    mapping = {"carryin": "CIN", "carryout": "COUT", "lcout": "O", "posedge:clk": "CLK",
               **{f"in{i}": f"I{i}" for i in range(4)}}
    gates, checks = {}, {}
    for op, a, b, *delays in rows:
        peak = max(Decimal(d.split(":")[-1]) for d in delays)
        if op == "IOPATH" and a in mapping and b in mapping:
            gates[mapping[a], mapping[b]] = peak
        elif b == "posedge:clk":
            edge, signal = a.split(":")
            pin = {"ce": "CEN", "sr": "SR"}.get(signal, mapping.get(signal))
            checks.setdefault(op, {}).setdefault(pin, {})[edge] = str(peak)
    require(set(gates) == paths._GATE.keys() - {("USER_SIGNAL_TO_GLOBAL_BUFFER", "GLOBAL_BUFFER_OUTPUT")},
            "missing LogicCell40 arcs")
    return gates, checks


def enrich(result, packed, timing, async_pins):
    gates, check = library()
    # Retain interconnect and global buffer estimates from the route. Recompute
    # the longest walk as fractional LC delays can change a reconvergent maximum.
    starts, parents, wires = timing
    for dest, incoming in parents.items():
        if dest in wires:
            continue
        cell, pin = dest.rsplit("/", 1)
        if packed["cells"][cell]["type"] == "ICESTORM_LC":
            for source in incoming:
                incoming[source] = gates[source.rsplit("/", 1)[1], pin]
    best = paths._longest(starts, parents)
    coverage = Counter()
    for row in result["paths"]:
        start, end = row["start"], row["end"]
        tag = "async_sr" if end in async_pins else row["kind"]
        coverage[tag] += 1
        row["class"] = tag
        row["cell_table_ps"] = row["cell_table_slack_ps"] = None
        if tag == "async_sr":
            # nextpnr emits a regular 100 ps setup here. It cannot establish
            # asynchronous deassertion recovery or removal.
            row["slack_ps"] = None
        if tag == "internal" and row["launch"] == "sample_clk":
            route, trace = best[end][start]
            setup = max(map(Decimal, check["SETUP"][end.rsplit("/", 1)[1]].values()))
            delay = gates["CLK", "O"] + route + setup
            row["cell_table_ps"] = str(delay)
            row["cell_table_slack_ps"] = str(Decimal(row["slack_ps"])+row["setup_ps"]-delay)
            row["cell_table_steps"] = [(pin, str(ps)) for pin, ps in trace]
    result["lc_checks_max_corner_ps"] = check
    result["lc_delays_max_corner_ps"] = {"/".join(k): str(v) for k, v in gates.items()}
    return dict(coverage)


def probes(module, sdf, periods):
    lines = sdf.splitlines(keepends=True)
    rejected = []
    for name, marker in (("wire", "INTERCONNECT "), ("carry", "IOPATH CIN COUT "),
                         ("clock_to_q", "IOPATH CLK O "), ("setup", "(negedge CLK)"),
                         ("edge", "(negedge CLK)")):
        old = next(line for line in lines if marker in line)
        changed = old.replace(marker, "(posedge CLK)") if name == "edge" else ""
        try:
            graph(module, sdf.replace(old, changed, 1), periods)
        except ValueError as error:
            require(any(token in str(error) for token in ("wire endpoints differ", "missing pin, arc",
                                                         "SDF wrong clock edge")), str(error))
            rejected.append(name)
        else:
            raise ValueError(f"accepted modified {name}")
    return rejected


def summarize(rows, period):
    worst = max(rows, key=lambda row: row["setup_ps"])
    recalculated = [p for p in rows if p["cell_table_ps"] is not None]
    table = max((Decimal(p["cell_table_ps"]) for p in recalculated), default=None)
    return dict(count=len(rows), control_estimates=sum(p["control_estimate"] for p in rows),
                sdf_max_ps=worst["setup_ps"], min_slack_ps=period-worst["setup_ps"],
                negative=sum(p["setup_ps"] > period for p in rows),
                start=worst["start"], end=worst["end"], period_ps=period,
                table_paths=len(recalculated), table_max_ps=str(table) if table else None,
                table_min_slack_ps=str(period-table) if table else None,
                table_negative=sum(Decimal(p["cell_table_ps"]) > period for p in recalculated)
                if recalculated else None)


def analyze(out: Path, periods: dict[str, int]):
    """Write the maximum per physical source/sink pair and return a compact audit."""
    require(set(periods) == set(EDGES) and all(type(p) is int and p > 0 for p in periods.values()),
            "expected two positive integer ns periods")
    periods = {k: p*1000 for k, p in periods.items()}
    module = json.loads((out/"routed.json").read_text())["modules"]["top"]
    settings = module["settings"]
    require(settings["arch.type"] == "hx1k" and settings["arch.package"] == "tq144", "wrong device")
    report = json.loads((out/"report.json").read_text())
    sdf = (out/"design.sdf").read_text()
    result, async_pins, checks, packed, timing = graph(module, sdf, periods)
    matched = verify(result, report, periods)
    coverage = enrich(result, packed, timing, async_pins)
    summary = result["summary"]
    summary["components"] = qualify(result, periods)
    summary["raw_nextpnr_groups"] = summary.pop("by_kind")
    summary["raw_nextpnr_clocks"] = summary.pop("per_clock")
    summary["per_clock"] = {clk: summarize([p for p in result["paths"] if p["class"] == "internal"
                                           and p["launch"] == clk], period)
                            for clk, period in periods.items()}
    summary.update(by_kind=coverage, edges=EDGES, checks=checks, matched=matched,
                   rejected=probes(module, sdf, periods), database=arcs.DATABASE,
                   recovery_removal="unverified", falling_cell_table="missing",
                   async_sr_pins=len(async_pins), cdc="unverified")
    artifact = out/"paths.json"
    artifact.write_text(json.dumps(result, sort_keys=True, separators=(",", ":"))+"\n")
    return dict(summary, paths_sha256=sha256(artifact.read_bytes()).hexdigest())


def walk(packed, sdf, periods):
    cells = packed["cells"]
    wires, delays, checks = paths._parse(cells, sdf)
    drivers = paths._wiring(cells, wires)
    starts, ends, parents = {}, {}, defaultdict(dict)
    for dst, (src, ps) in wires.items():
        parents[dst][src] = ps
    ports = {net: (name if len(port["bits"]) == 1 else f"{name}[{i}]", port["direction"])
             for name, port in packed["ports"].items() for i, net in enumerate(port["bits"])}
    for name, cell in cells.items():
        cfg, pins = cell["parameters"], {pin for pin, bits in cell["connections"].items() if bits}
        base = name+"/"

        def comb(a, b):
            parents[base+b][base+a] = delays.pop((name, a, b))

        if cell["type"] == "SB_IO":
            label, direction = ports.pop(cell["connections"]["PACKAGE_PIN"][0])
            if direction == "input":
                require(pins == {"PACKAGE_PIN", "D_IN_0"} and int(cfg["PIN_TYPE"], 2) == 1, name)
                starts[base+"D_IN_0"] = paths._Terminal(port=label)
            else:
                require(pins == {"PACKAGE_PIN", "D_OUT_0"} and int(cfg["PIN_TYPE"], 2) == 25, name)
                ends[base+"D_OUT_0"] = paths._Terminal(port=label)
        elif cell["type"] == "SB_GB":
            comb("USER_SIGNAL_TO_GLOBAL_BUFFER", "GLOBAL_BUFFER_OUTPUT")
        else:
            ff = cfg["DFF_ENABLE"] == "1"
            require(ff == ("CLK" in pins) and (cfg["CARRY_ENABLE"] == "1") == ("COUT" in pins)
                    and pins <= {"COUT","CIN","O","CLK","SR","CEN","I0","I1","I2","I3"}, name)
            if "COUT" in pins:
                for pin in pins & {"CIN", "I1", "I2"}:
                    comb(pin, "COUT")
            inputs = pins & {"I0","I1","I2","I3"}
            if ff:
                starts[base+"O"] = paths._Terminal(base+"CLK", None, delays.pop((name,"CLK","O")))
                for pin in inputs | ({"SR","CEN"} & pins):
                    a, b = (checks.pop((name, pin, "CLK", e)) for e in arcs.EDGES)
                    require(a == b, f"asymmetric setup {name}/{pin}")
                    ends[base+pin] = paths._Terminal(base+"CLK", None, a)
            elif "O" in pins:
                lut = int(cfg["LUT_INIT"], 2)
                # Packed constant feeding the carry input shares the physical
                # LC with that carry. Only sensitizable LUT inputs reach O.
                live = [pin for pin in inputs if any(((lut>>i) ^ (lut>>(i ^ (1<<int(pin[1]))))) & 1
                                                    for i in range(16))]
                if not live:
                    starts[base+"O"] = paths._Terminal(constant=lut & 1)
                for pin in live:
                    comb(pin, "O")
    require(not (ports or delays or checks), "unconsumed SDF arc or package input")
    require(drivers == starts.keys() | (parents.keys() - wires.keys()), "unclassified driver")
    arrivals = paths._longest(starts, parents)
    clocks = {s.clock_pin for s in starts.values() if s.clock_pin}
    routes = paths._clock_routes(starts, clocks, arrivals, periods)
    rows, constants = [], []
    for end, sink in sorted(ends.items()):
        dst = routes[sink.clock_pin]["clock"] if sink.clock_pin else None
        for start, (ps, steps) in sorted(arrivals[end].items()):
            src = starts[start]
            if src.constant is not None:
                constants.append(dict(start=start,end=end,drive=src.constant,steps=steps))
                continue
            clk = routes[src.clock_pin]["clock"] if src.clock_pin else None
            tag = ("internal" if clk == dst else "cross") if clk and dst else (
                "input" if dst else "output" if clk else "bypass")
            total = ps + src.sdf_ps + sink.sdf_ps
            rows.append(dict(start=start, end=end, kind=tag, launch=clk, capture=dst, steps=steps,
                             input_port=src.port, output_port=sink.port,
                             launch_pin=src.clock_pin, capture_pin=sink.clock_pin, setup_ps=total,
                             sdf_cq_ps=src.sdf_ps, sdf_check_ps=sink.sdf_ps,
                             control_estimate=end.endswith(("/SR", "/CEN")),
                             slack_ps=periods[clk]-total if tag=="internal" else None))
    raw = {clk:dict(sdf_max_ps=max(p["setup_ps"] for p in rows if p["kind"]=="internal"
                                    and p["launch"]==clk)) for clk in periods}
    summary = dict(wires=len(wires), starts=len(starts), ends=len(ends), clock_pins=len(clocks),
                   constants=len(constants), pairs=len(rows), by_kind=dict(Counter(p["kind"] for p in rows)),
                   per_clock=raw, hold="unverified", pad_delay="unverified", skew="unverified")
    return dict(paths=rows, constants=constants, clocks=routes, summary=summary), (starts,parents,wires)
