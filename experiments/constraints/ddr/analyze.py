"""Observe OpenSTA's effective constraints and actual edge-specific paths separately."""
from decimal import Decimal
from itertools import product
import re

from ...stage7d.measure import digest
from .ports import CONFIG, PORTS, expected


def fs(text):
    n = Decimal(text) * 1_000_000
    if int(n) != n:
        raise ValueError("unexpected time precision")
    return int(n)


def ps(text):
    if fs(text) % 1000:
        raise ValueError(f"board budget must be exact ps: {text}")
    return fs(text) // 1000


def one(pattern, text):
    items = re.findall(pattern, text, re.MULTILINE)
    if len(items) != 1:
        raise ValueError(f"expected one {pattern}, got {items[:3]}")
    return items[0]


def effective(text):
    """Read back exactly what write_sdc retained, including every load and transition."""
    header = "create_clock -name clk -period 10.000000 -waveform {0.000000 5.000000} [get_ports {clk}]"
    if one(r"^create_clock .*$", text) != header:
        raise ValueError("wrong effective clock")
    loads, slews, found = {}, {}, {}
    for line in text.splitlines():
        if line.startswith(("set_load ", "set_input_transition ")):
            kind, value, port = one(r"^(set_load -pin_load|set_input_transition) ([\d.]+) "
                                    r"\[get_ports \{([^}]+)\}\]$", line)
            dest = loads if kind.startswith("set_load") else slews
            if port in dest:
                raise ValueError("duplicate environment")
            dest[port] = ps(value)
        elif line.startswith("set_"):
            direction, value, edge, data, mode, port = one(
                r"^set_(input|output)_delay (-?[\d.]+) -clock \[get_clocks \{clk\}\]"
                r"( -clock_fall)? -(rise|fall) -(min|max) -add_delay \[get_ports \{([^}]+)\}\]$", line)
            key = port, "fall" if edge else "rise", data, mode
            if key in found or port not in PORTS or (direction == "output") != port.startswith("sum"):
                raise ValueError(f"wrong effective item {key}")
            found[key] = ps(value)
    if (loads != {f"sum[{i}]": 10*(i+1) for i in range(5)}
            or slews != {k: 100 for k in PORTS if not k.startswith("sum")}):
        raise ValueError("missing or incorrect load or input transition")
    return found


def path(text, port, pin):
    out = port.startswith("sum")
    cell = pin.split("/")[0]
    first, last, mode = one(r"^(\S+) .*\nEndpoint: (\S+) .*\nPath Group: clk\nPath Type: (min|max)$", text)
    if (first, last) != ((cell, port) if out else (port, cell)):
        raise ValueError(f"wrong endpoints {first}/{last} vs {port}/{pin}")
    clocks = re.findall(r"\s+([-\d.]+)\s+clock clk \((rise|fall) edge\)", text)
    if len(clocks) != 2 or clocks[0 if out else 1][1] != "rise":
        raise ValueError(f"internal launch or capture edge changed: {clocks}")
    ref = clocks[1 if out else 0][1]
    launch, capture = [fs(t) for t, _ in clocks]
    if any(value % 10_000_000 != (5_000_000 if edge == "fall" else 0)
           for value, (_, edge) in zip((launch, capture), clocks)):
        raise ValueError(f"edge phase changed {clocks}")
    if capture-launch != (10_000_000 if mode == "max" else 0) - (5_000_000 if ref == "fall" else 0):
        raise ValueError("wrong launch/capture cycle")
    start = one(r" ([v^]) " + re.escape(pin) + r" ", text)
    stop = one(r" ([v^]) " + re.escape(port) + r" ", text)
    if start != stop:
        raise ValueError("data transition changed between pin and port")
    value, kind = one(r"^\s*(-?[\d.]+)\s+[-\d.]+[\s^v]+(input|output) external delay$", text)
    if out != (kind == "output"):
        raise ValueError("wrong delay direction")
    budget = ps(value) * (-1 if out else 1)
    arrivals = re.findall(r"([-\d.]+)\s+data arrival time", text)
    deadlines = re.findall(r"([-\d.]+)\s+data required time", text)
    if len(arrivals) != 2 or len(deadlines) != 2:
        raise ValueError("truncated timing arithmetic")
    arrival, required = fs(arrivals[0]), fs(deadlines[0])
    if arrival != -fs(arrivals[1]) or required != fs(deadlines[1]):
        raise ValueError("inconsistent arrival or deadline")
    if not out:
        at_input = one(r"([-\d.]+) ([v^]) " + re.escape(port) + r" ", text)
        if abs(fs(at_input[0]) - (launch + budget * 1000)) > 2:
            raise ValueError("input delay did not set the port arrival")
    if out and abs(required - (capture - budget * 1000)) > 2:
        raise ValueError("output external delay did not set the required time")
    slack, status = one(r"([-\d.]+)\s+slack \((MET|VIOLATED)\)", text)
    margin = fs(slack)
    if ((margin < 0) != (status == "VIOLATED") or
            abs(margin - (arrival-required)*(1 if mode == "min" else -1)) > 2):
        raise ValueError("inconsistent slack")
    return (port, ref, "rise" if start == "^" else "fall", mode), (budget, margin, arrival-launch)


def observations(text, pins):
    if not text.endswith("END 13\n") or not re.search(r"^clk\s+10\.00\s+0\.00\s+5\.00$", text, re.M):
        raise ValueError("incomplete clock or path report")
    rows, endpoints = {}, {}
    for block in text.split("\nBIT ")[1:]:
        header, *parts = block.split("Startpoint: ")
        port, pin = header.split()
        if port in endpoints or pins.get(port) != pin or len(parts) >= 32:
            raise ValueError(f"stale or capped endpoint {port} {pin}")
        endpoints[port] = pin
        for item in parts:
            key, result = path(item, port, pin)
            if key in rows:
                raise ValueError(f"duplicate path {key}")
            rows[key] = result
    if endpoints != pins:
        raise ValueError("incomplete endpoint list")
    return rows


def skew(rows, members):
    """Use the same rising launch and reference, independent of external budgets."""
    required = {f"sum[{i}]" for i in range(5)}
    if len(members) != 5 or set(members) != required:
        raise ValueError("skew member mismatch")
    lanes = {}
    for port, trans, mode in product(members, ("rise", "fall"), ("min", "max")):
        for ref in ("rise", "fall"):
            if (port, ref, trans, mode) not in rows:
                raise ValueError("incomplete skew evidence")
        lanes[port, trans, mode] = rows[port, "rise", trans, mode][2]
        if abs(lanes[port, trans, mode] - rows[port, "fall", trans, mode][2]) > 2:
            raise ValueError("arrival depends on an unrelated external reference edge")
    diffs = [(late-early, a, b) for a, early in lanes.items() for b, late in lanes.items()
             if a[2] == "min" and b[2] == "max" and a[0] != b[0]]
    gap, a, b = max(diffs)
    verdict = {str(limit): gap <= limit*1000 for limit in CONFIG["sum"]["skew_ps"]}
    if len(diffs) != 80 or verdict != {"1000": True, "1": False}:
        raise ValueError("skew control did not discriminate")
    return dict(ordered_checks=len(diffs), early=list(a), early_fs=lanes[a], late=list(b),
                late_fs=lanes[b], interval_fs=gap, within_ps=verdict)


def check(folder, scene, stamps, pins):
    for ext in ("sdc", "tcl", "effective", "log"):
        if digest(folder/(scene+"."+ext)) != stamps[ext]:
            raise ValueError(f"stale {scene}.{ext}")
    kept = effective((folder/(scene+".effective")).read_text())
    found = observations((folder/(scene+".log")).read_text(), pins)
    if kept != {k: value for k, (value, _, _) in found.items()}:
        raise ValueError("timing report and effective external delays disagree")
    want = expected()
    missing, changed = set(), {}
    if scene == "overwrite":
        missing = {k for k in want if k[1] == "rise"}
    elif scene == "missing":
        missing = {k for k in want if k[:3] == ("sum[4]", "fall", "fall")}
    elif scene == "wrong_edge":
        missing.add(("rhs[2]", "fall", "rise", "max"))
        changed["rhs[2]", "rise", "rise", "max"] = 221
    elif scene == "wrong_budget":
        changed["sum[1]", "rise", "fall", "min"] = 48
    elif scene == "tight":
        want["sum[4]", "rise", "rise", "min"] = -900
    diff = {k: v for k, v in kept.items() if want.get(k) != v}
    violations = {k: v[1] for k, v in found.items() if v[1] < 0}
    if (want.keys()-kept.keys() != missing or diff != changed or
        set(violations) != ({("sum[4]", "rise", "rise", "min")} if scene == "tight" else set())):
        raise ValueError(f"unexpected coverage, delay or violation for {scene}: {diff} {violations}")
    summary = dict(retained=len(kept), observed=len(found), matched=len(kept)-len(diff),
                   missing=sorted(" ".join(k) for k in missing),
                   incorrect_ps={" ".join(k): v for k, v in diff.items()},
                   violated_fs={" ".join(k): v for k, v in violations.items()},
                   worst_fs=min(row[1] for row in found.values()))
    return summary, found
