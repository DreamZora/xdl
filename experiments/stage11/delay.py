"""Recompute register-to-register max delay in nextpnr 0.9 iCE40 SDF, in ps.

This intentionally small reader accepts only the measured scalar subset. It
cannot sign off min delays, I/O paths, skew or generated clocks.
"""
from collections import defaultdict
from functools import cache
import re

PAIR = r"\((\d+):\1:\1\) \(\1:\1:\1\)"
CHECK = re.compile(r"\(SETUPHOLD \((pos|neg)edge (\w+)\) \(posedge CLK\) "
                   r"\((\d+):\3:\3\) \(0:0:0\)\)")


def arcs(text):
    if text.count("(TIMESCALE 1ps)") != 1:
        raise ValueError("expected SDF in ps")
    graph = defaultdict(list)
    launch, required = {}, {}
    cell = None
    for n, line in enumerate(text.replace("\\", "").splitlines(), 1):
        line = line.strip()
        if line.startswith("(INSTANCE "):
            cell = line[10:-1]
        elif line.startswith(("(IOPATH ", "(INTERCONNECT ")):
            kind, src, dst, delays = line[1:-1].split(maxsplit=3)
            match = re.fullmatch(PAIR, delays)
            if not match:
                raise ValueError(f"unsupported delay at SDF line {n}")
            ps = int(match[1])
            if kind == "IOPATH":
                src, dst = f"{cell}/{src}", f"{cell}/{dst}"
                if src.endswith("/CLK"):
                    if dst in launch:
                        raise ValueError(f"duplicate launch at {dst}")
                    launch[dst] = ps, n
                    continue
            graph[dst].append((src, ps, kind, n))
        elif line.startswith("(SETUPHOLD "):
            match = CHECK.fullmatch(line)
            if not match:
                raise ValueError(f"unsupported setup arc at SDF line {n}")
            edge, port, ps = match.groups()
            pin = f"{cell}/{port}"
            pair = required.setdefault(pin, {})
            if edge in pair:
                raise ValueError(f"duplicate setup arc at {pin}")
            pair[edge] = int(ps), n
    if not launch or not required:
        raise ValueError("no complete register checks")
    for pin, checks in required.items():
        if set(checks) != {"pos", "neg"} or checks["pos"][0] != checks["neg"][0]:
            raise ValueError(f"missing or unequal setup checks on {pin}")
    return graph, launch, {pin: v["pos"] for pin, v in required.items()}


def maximum(text, cells, prefer=None):
    graph, launch, endpoints = arcs(text)
    regs = {n: c for n, c in cells.items() if c["parameters"].get("DFF_ENABLE") == "1"}
    expected = {f"{n}/{p}" for n, c in regs.items() for p, b in c["connections"].items()
                if b and p in ("CEN", "SR", "I0", "I1", "I2", "I3")}
    if set(launch) != {n+"/O" for n in regs} or set(endpoints) != expected:
        raise ValueError(f"incomplete SDF pins: {sorted(expected ^ endpoints.keys())[:4]}")

    @cache
    def best(pin):
        if pin in launch:
            ps, line = launch[pin]
            return ps, ((pin, "CLK_Q", ps, line),)
        choices = []
        for src, ps, kind, line in graph.get(pin, ()):
            prefix = best(src)
            if prefix:
                delay, trace = prefix
                choices.append((delay+ps, trace+((pin, kind, ps, line),)))
        return max(choices, default=None)

    paths = []
    for pin, (setup, line) in endpoints.items():
        arrival = best(pin)
        if arrival:
            ps, trace = arrival
            paths.append((ps+setup, trace+((pin, "SETUP", setup, line),)))
    if not paths:
        raise ValueError("missing register-to-register paths")
    total, path = max(paths)
    ties = sorted(trace[-1][0] for ps, trace in paths if ps == total)
    if prefer is not None:
        if prefer not in ties:
            raise ValueError("critical endpoint mismatch between SDF and routed report")
        path, = [trace for ps, trace in paths if ps == total and trace[-1][0] == prefer]
    wire = sum(ps for _, kind, ps, _ in path if kind == "INTERCONNECT")
    return dict(registers=len(regs), setup_pins=len(expected), register_driven_pins=len(paths),
                other_pins=len(expected)-len(paths), tied_pins=ties,
                delay_ps=total, wire_ps=wire, cell_ps=total-wire, path=[list(step) for step in path])
