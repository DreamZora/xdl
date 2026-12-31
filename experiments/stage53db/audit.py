"""Cross-check SDF arc by arc, then recompute every observed setup endpoint."""
from math import ceil
import json
import re

from xumi_tools.coverage import require
from .library import INPUTS, OUTPUTS, packed, worst

CLOCK = "clk$SB_IO_IN_$glb_clk"
EVENT = "posedge " + CLOCK


def parse_sdf(path):
    text = path.read_text()
    require("(TIMESCALE 1ps)" in text, "wrong SDF unit")
    nets, arcs, checks = {}, {}, {}
    scope = None
    for line in text.splitlines():
        fields = line.strip(" ()").split()
        if fields and fields[0] == "INSTANCE":
            scope = fields[1] if len(fields) == 2 else None
        if not fields or fields[0] not in ("INTERCONNECT", "IOPATH", "SETUPHOLD"):
            continue
        pair = []
        for token in fields[-2:]:
            a, b, c = map(int, token.strip("()").split(":"))
            require(a == b == c, "unexpected SDF corner")
            pair.append(a)
        if fields[0] == "SETUPHOLD":
            if fields[4] == "CLK)":
                key = (scope, fields[1][1:], fields[2][:-1])
                require(key not in checks, "duplicate setup/hold")
                checks[key] = tuple(pair)
        elif fields[0] == "INTERCONNECT":
            key = (fields[1], fields[2])
            require(key not in nets and pair[0] == pair[1], "ambiguous interconnect")
            nets[key] = pair[0]
        else:
            key = (scope, fields[1], fields[2])
            require(key not in arcs and pair[0] == pair[1], "ambiguous SDF data arc")
            arcs[key] = pair[0]
    return nets, arcs, checks


def verify(work, data, params):
    obj = json.loads((work/"routed.json").read_bytes())["modules"]["top"]
    cells = obj["cells"]
    (name, dsp), = [(k, v) for k, v in cells.items() if v["type"] == "ICESTORM_DSP"]
    require({k: int(v, 2) for k, v in dsp["parameters"].items()} == params, "packed mode changed")
    registered = bool(params["A_REG"])
    nets, arcs, checks = parse_sdf(work/"timing.sdf")
    actual = {(a,b): n for (scope,a,b), n in arcs.items() if scope == name}
    ports = dsp["connections"]
    inputs = {packed(i): i for i in INPUTS if ports.get(packed(i))}
    outputs = {packed(o): o for o in OUTPUTS if ports.get(packed(o))}
    active_bits = 16 if params["A_SIGNED"] and not params["MODE_8x8"] else 8
    require(set(inputs) == {f"{side}_{i}" for side in "AB" for i in range(active_bits)}
            and len(outputs) == 32, "missing routed data")
    if registered:
        expected = {("CLK", p): int(data["CLK", o]) for p,o in outputs.items()}
        edges = {(e,p): tuple(ceil(worst(data,i,k)) for k in ("SETUP","HOLD"))
                 for p,i in inputs.items() for e in ("posedge","negedge")}
    else:
        expected = {(a,b): int(data[i,o]) for a,i in inputs.items() for b,o in outputs.items()
                    if (i,o) in data}
        edges = {}
    require(actual == expected, "SDF data arcs differ from original mode")
    require({(e,p): v for (s,e,p),v in checks.items() if s == name} == edges, "SDF clock checks")

    clocks = {dst[:-4]: delay for (_,dst), delay in nets.items() if dst.endswith("/CLK")}
    incoming, outgoing = {}, {}
    for (source, sink), delay in nets.items():
        a, pin = source.rsplit("/", 1)
        b, port = sink.rsplit("/", 1)
        if b == name and port in inputs:
            require(port not in incoming, "multiple drivers for a DSP data input")
            incoming[port] = (a, clocks[a]+arcs[a, "CLK", pin]+delay)
        if a == name and pin in outputs:
            require(pin not in outgoing, "unexpected DSP output fanout")
            outgoing[pin] = (b, port, delay, checks[b, "posedge", port][0]-clocks[b])
    require(incoming.keys() == inputs.keys() and set(outgoing) == {f"O_{i}" for i in range(16)},
            "incomplete DSP interconnect")
    require(len({v[0] for v in incoming.values()}) == len({v[0] for v in outgoing.values()}) == 16,
            "wrong number of distinct registers")
    delays, arrivals = [], {}
    if registered:
        for pin, (_, delay) in incoming.items():
            arrivals[name,pin] = delay
            delays.append((delay+edges["posedge",pin][0]-clocks[name],)*2)
    for pin, (ff, port, route, setup) in outgoing.items():
        if registered:
            paths = [(clocks[name], data["CLK", outputs[pin]])]
        else:
            paths = [(entry, data[inputs[p],outputs[pin]]) for p,(_,entry) in incoming.items()
                     if (inputs[p],outputs[pin]) in data]
        arrivals[ff,port] = max(entry+int(arc)+route for entry,arc in paths)
        delays.extend((entry+int(arc)+route+setup, entry+ceil(arc)+route+setup) for entry,arc in paths)

    report = json.loads((work/"report.json").read_bytes())
    timed = {(e["cell"],e["port"]): round(e["delay"][1]*1000)
             for net in report["detailed_net_timings"] for e in net["endpoints"]
             if net["event"] == e["event"] == EVENT}
    require(timed == arrivals, "per-pin arrival mismatch")
    path, = [p["path"] for p in report["critical_paths"] if p["from"] == p["to"] == EVENT]
    exact = max(d[0] for d in delays)
    require(sum(round(s["delay"]*1000) for s in path) == exact, "critical path mismatch")
    freq = report["fmax"][CLOCK]
    require(freq["constraint"] == 50 and abs(1e6/freq["achieved"]-exact) < 1, "wrong frequency")
    return dict(paths=len(delays), sdf_arcs=len(actual), setuphold=len(edges), arrivals=len(arrivals),
                period_ps=exact, ceil_ps=max(d[1] for d in delays), slack_ps=20000-exact,
                start=path[0]["from"]["cell"], end=path[-1]["to"]["cell"],
                scope="boundary_only" if registered else "combinational")
