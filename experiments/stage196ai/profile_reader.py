"""Independent byte, wiring, timing and rational policy checks for the P tasks."""
from collections import Counter
from fractions import Fraction
from itertools import product
import json
import tomllib

from .profile_fabric import PACKAGE, PINS, SLOTS, part

REVISION = "xumi-profile-v1"
PROFILES = tuple(f"{kind}-{i}" for kind in ("area", "balanced", "timing") for i in (1, 2, 3))
SHARED, DUAL = (0, 0), (1, 2)
# Enumerate from physical output access, including the two dominated mixtures.
PLACEMENTS = tuple(product((0, 1), (0, 2)))


def require(ok, *reason):
    if not ok:
        raise ValueError(reason)


def delays(task, placement):
    return {out: task.shared if slot == 0 else task.dual
            for out, slot in zip("lr", placement, strict=True)}


def score(opt, area, time):
    return {
        "area-1": (2 * area + time,), "area-2": (4 * area + time,), "area-3": (area, time),
        "balanced-1": (area + time,), "balanced-2": (area**2 + time**2,),
        "balanced-3": (max(area, time), area + time),
        "timing-1": (area + 2 * time,), "timing-2": (area + 4 * time,), "timing-3": (time, area),
    }[opt]


def cost(task, placement, period):
    return Fraction(len(set(placement)), 10), Fraction(max(delays(task, placement).values()), period)


def ranking(task, opt, period=1000):
    feasible = {p: cost(task, p, period) for p in PLACEMENTS
                if max(delays(task, p).values()) <= period}
    ranks = {}
    for p, (a, t) in feasible.items():
        if not any(b <= a and u <= t and (b, u) != (a, t) for b, u in feasible.values()):
            ranks[p] = score(opt, a, t), max(a, t), a + t, a
    return sorted(ranks, key=ranks.get)


def decode(task, image, period):
    """Bits 0..3 are the four outputs in address order a+2b; no report is needed."""
    require(len(image) == 10, "frame length", len(image))
    drivers = {}
    values = {}
    for dest, bit in zip("lr", (4, 5)):
        active = [i for i, byte in enumerate(image) if byte >> bit & 1]
        require(len(active) == 1, "driver count", dest, active)
        pos = drivers[dest] = active[0]
        require(pos in (0, bit - 3), "nonexistent edge", pos, dest)
        require(image[pos] & 0xc0 == 0xc0, "undriven table input", pos)
        values[dest] = []
        for b, a in product(range(2), repeat=2):
            address = a + 2 * b
            actual = image[pos] >> address & 1
            require(actual == task.truth >> address & 1, "truth", dest, pos, a, b, actual)
            values[dest].append(actual)
    for i, byte in enumerate(image):
        require(i in drivers.values() or byte == 0, "unused slot", i, byte)
    placement = tuple(drivers.values())
    times = delays(task, placement)
    require(max(times.values()) <= period, "late image", times, period)
    return dict(image=image.hex(), drivers=drivers, values=values, occupied=len(set(placement)),
                paths_ps=times, period_ps=period)


def switches(placement):
    left, right = placement
    return {f"l{left}", f"r{right}"} | {f"{pin}{i}" for pin in "ab" for i in placement}


def physical(data, report, bundle, observed):
    """Reconstruct every net from its driver, then every hop from the wire index."""
    placement = tuple(observed["drivers"].values())
    cells = json.loads((bundle / "circuit.json").read_text())["cells"]
    layout = json.loads((bundle / "layout.json").read_text())
    image = bytes.fromhex(observed["image"])
    resource = dict(input=2, clock=1, output=2, lut=observed["occupied"])
    require(Counter(c["kind"] for c in cells) == resource == report["resources"], "resources", cells)
    require(len(set(layout["sites"])) == len(cells), "site reuse")
    drivers, sinks = {}, {}
    sites = []
    for cell, loc in zip(cells, layout["sites"], strict=True):
        site = data["sites"][loc]
        sites.append(site["name"])
        kind = cell["kind"]
        if kind == "lut":
            pos = SLOTS.index(site["name"])
            require(site["base"] == 8 * pos and site["claims"] == {"positions": 1}
                    and cell["params"] == [image[pos] >> i & 1 for i in range(4)], "LUT", cell)
            drivers[cell["outputs"]["O"]] = f"z{pos}"
            for pin, name in (("I0", "x"), ("I1", "y")):
                sinks[f"{name}{pos}"] = cell["inputs"][pin]
        else:
            port = cell["name"]
            expected = "clock" if port == "clk" else "input" if port in ("a", "b") else "output"
            require(site["pad"] == PINS[port] and expected == kind, "pad", cell, site)
            if kind == "output":
                sinks[port] = cell["inputs"]["I"]
            else:
                drivers[cell["outputs"]["O"]] = port
    expected = switches(placement)
    pairs = {(edge["from"], edge["to"]) for edge in data["switches"] if edge["name"] in expected}
    require({(drivers[n], wire) for wire, n in sinks.items()} == pairs, "netlist connectivity")
    routes = {}
    for net, steps in layout["routes"].items():
        names = routes[int(net)] = []
        for wire, index in steps:
            source = data["wires"][wire]
            edge = [e for e in data["switches"] if e["from"] == source][index]
            require(drivers[int(net)] == source and sinks[edge["to"]] == int(net), "route", net, edge)
            names.append(edge["name"])
    used = Counter(name for path in routes.values() for name in path)
    require(used == Counter(expected) and report["switches"] == len(expected), "switches", used)
    if "optimization" in report:
        mapping, selected, paths = json.loads(report["optimization"]["winner"])
        require(sites == selected and report["mapping"] == mapping
                and dict(paths) == {net: sorted(path) for net, path in routes.items()}, "winner layout")
    return cells


def paths(report, cells, measured):
    scenarios = report["timing_analysis"]["scenarios"]
    require(scenarios["status"] == "met" and scenarios["missing"] == 0, "timing status", scenarios)
    actual = {}
    period = measured["period_ps"]
    for row in scenarios["corners"]["nominal"]["checks"]:
        src = cells[row["path"]["from"]]["name"]
        dest = cells[row["path"]["to"]]["name"]
        kind = row["check"]
        key = src, dest, kind
        require(key not in actual and row["missing"] is None and row["clock"] == "clk"
                and row["endpoint"] == dest and row["pin"] == "I"
                and row["launch_rising"] and row["capture_rising"]
                and Fraction(row["reference_ps"]) == (period if kind == "setup" else 1), row)
        actual[key] = Fraction(row["slack_ps"])
    expected = {(src, dst, kind): period - ps if kind == "setup" else ps
                for dst, ps in measured["paths_ps"].items()
                for src, kind in product("ab", ("setup", "hold"))}
    require(expected == actual, "per-path slack", expected, actual)


def endpoints(left, right, period):
    values = {}
    for name, delay in (("l", left), ("r", right)):
        for kind, slack in (("setup", period - delay), ("hold", delay)):
            target = ["nominal", "clk", name, "I", kind, True, True]
            values[json.dumps(target, separators=(",", ":"))] = str(slack)
    return values


def selection(task, opt, period, report, gap=False):
    require(report["profile"] == opt and report["revision"] == REVISION
            and report["available"] == {"positions": 10} and report["timing_applicable"],
            "profile", opt, report)
    ref = {k: str(period if json.loads(k)[4] == "setup" else 1) for k in endpoints(0, 0, period)}
    require(report["reference_ps"] == ref, "reference windows", report["reference_ps"])
    rows = {}
    for row in report["candidates"]:
        _, sites, routes = json.loads(row["key"])
        hops = Counter(name for _, path in routes for name in path)
        matches = [p for p in PLACEMENTS if Counter(switches(p)) == hops]
        require(len(matches) == 1, "candidate wiring", row)
        p = matches[0]
        expected = Counter([*(f"pad_{pin}" for pin in PINS), *(SLOTS[i] for i in set(p))])
        require(p not in rows and Counter(sites) == expected, "candidate sites", row)
        rows[p] = row
        area, time = cost(task, p, period)
        require(row["occupied"] == {"positions": len(set(p))}
                and Fraction(row["area"]) == area == Fraction(row["peak"]), "area", row)
        if gap:
            reasons = " ".join(row["rejected"])
            require(row["score"] is None and row["timing"] is None and not row["slack_ps"]
                    and all(f"missing comb {port}.PAD->O" in reasons for port in "ab"),
                    "missing input arc", row)
            continue
        slack = endpoints(*delays(task, p).values(), period)
        require(Fraction(row["timing"]) == time and row["slack_ps"] == slack,
                "endpoint timing", slack, row)
        if time > 1:
            require(row["score"] is None and any("negative slack" in s for s in row["rejected"]),
                    "late candidate", row)
        else:
            require(not row["rejected"] and tuple(map(Fraction, row["score"])) == score(opt, area, time),
                    "policy score", row)
    require({SHARED, DUAL} <= rows.keys(), "incomplete S/D search", tuple(rows))
    ranked = [] if gap else ranking(task, opt, period)
    for p, row in rows.items():
        if row["rejected"] or p in ranked:
            require(row["dominated_by"] is None, "spurious dominance", p)
        else:
            require(row["dominated_by"] in [rows[k]["key"] for k in ranked], "mixed placement", row)
    for index, field in enumerate(("winner", "runner_up")):
        key = rows[ranked[index]]["key"] if index < len(ranked) else None
        require(report[field] == key, field, opt, report[field], key)
    witness = rows[DUAL]["key"] if not ranked and not gap else None
    reason = ("score" if len(ranked) > 1 else "only_eligible" if ranked else None)
    require(report["witness"] == witness and report["decided_by"] == reason,
            "decision", report["decided_by"], report["witness"])
    delta = None
    if len(ranked) == 2:
        a, b = (rows[p]["slack_ps"] for p in ranked)
        delta = dict(occupied={"positions": len(set(ranked[0])) - len(set(ranked[1]))},
                     slack_ps={key: str(int(a[key]) - int(b[key])) for key in a if a[key] != b[key]})
    require(report["winner_minus_runner_up"] == delta, "decision delta", delta)
    return dict(profile=opt, revision=REVISION, decided_by=reason, candidates=[
        dict(drivers=p, area=row["area"], timing=row["timing"], score=row["score"],
             rejected=bool(row["rejected"])) for p, row in rows.items()])


def read(task, bundle, config, period, opt, source, data):
    observed = decode(task, (bundle / "image.bit").read_bytes(), period)
    report = json.loads((bundle / "report.json").read_text())
    require(report["implementation"] == "native" and report["part"] == part(task)
            and report["package"] == PACKAGE and report["revision"] == "r1"
            and report["config"] == config and report["pins"] == PINS and report["seed"] == 1
            and report["top"] == "pair" and report["image_bytes"] == 10, "identity", report)
    cells = physical(tomllib.loads(data), report, bundle, observed)
    paths(report, cells, observed)
    if opt is None:
        require("optimization" not in report, "implicit policy")
    else:
        policy = report["optimization"]
        require(policy["source"] == source and policy["opt"] == opt, "policy origin", policy)
        observed.update(selection(task, opt, period, policy), source=source)
        require(tuple(observed["drivers"].values()) == ranking(task, opt, period)[0],
                "wrong physical winner", opt, observed)
    return observed
