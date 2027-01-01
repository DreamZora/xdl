"""Independent, exhaustive reader for the two small direct-wire architectures."""
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from itertools import product
import json
import tomllib

from experiments.stage72 import require

# Each entry is (image byte, tracks, longest path in ps, runner-up tracks).
LANES = {
    "area-3": (1, 15, 990, 17), "area-2": (8, 17, 880, 20), "area-1": (5, 20, 790, 23),
    "balanced-1": (3, 23, 750, 35), "balanced-2": (6, 35, 640, 52), "balanced-3": (0, 52, 520, 35),
    "timing-1": (2, 72, 400, 83), "timing-2": (7, 83, 360, 72), "timing-3": (4, 99, 340, 83),
}


def decode(image, outputs):
    """Decode the wire format before consulting any producer metadata."""
    require(len(image) == (9 if outputs == "q" else 3), "wrong frame length")
    drivers = {}
    for out, bit in zip(outputs, (2, 1)):
        active = [i for i, byte in enumerate(image) if byte & bit]
        require(len(active) == 1, (out, "drivers", active))
        pos = drivers[out] = active[0]
        require(image[pos] & 12 == 12, (out, "unconnected input"))
        for a, b in product(range(2), repeat=2):
            actual = image[pos] >> (7 - a - 2 * b) & 1
            expected = (a ^ b) if outputs == "q" else (a & (1 - b))
            require(actual == expected, (out, pos, a, b, actual, expected))
    require(all(not byte for i, byte in enumerate(image) if i not in drivers.values()), "unused table")
    if outputs == "q":
        require(image[drivers["q"]] & 1 == 0, "reserved switch")
    else:
        require(drivers in ({"q": 0, "r": 0}, {"q": 1, "r": 2}), "impossible route")
    return drivers


@dataclass
class Choice:
    drivers: dict
    switches: set
    used: int
    area: Fraction
    paths: dict
    references: dict

    def slack(self):
        result = {}
        for (_, dst), window in self.paths.items():
            if window is None:
                return None
            for check, ps in window.items():
                key = dst, check
                result[key] = min(ps, result.get(key, ps))
        return result

    def timing(self):
        return max(max(0, 1 - Fraction(ps, self.references[kind]))
                   for (_, kind), ps in self.slack().items())

    def score(self, opt):
        a, t = self.area, self.timing()
        return {
            "area-3": (a, t), "area-2": (4 * a + t,), "area-1": (2 * a + t,),
            "balanced-1": (a + t,), "balanced-2": (a * a + t * t,), "balanced-3": (max(a, t), a + t),
            "timing-1": (a + 2 * t,), "timing-2": (a + 4 * t,), "timing-3": (t, a),
        }[opt]


def choices(device, outputs, period, output_min):
    """Enumerate by the source of each physical output, not by a compiler key."""
    capacity = device["pools"]["tracks"]
    slots = {s["base"] // 8: s for s in device["sites"] if s["mode"] == "pair"}
    edges = {(s["from"], s["to"]): s for s in device["switches"]}
    candidates = [[i for i, s in slots.items() if (s["pins"]["z"], out) in edges] for out in outputs]
    model = device["scenarios"]
    corner = model["corners"]["bench"]
    comb = {key: cell["comb"] for key, cell in corner["cells"].items()}
    references = {"setup": period, "hold": model["hold_scale_ps"]}
    for placement in product(*candidates):
        active = [slots[i] for i in set(placement)]
        occupied = [resource for s in active for resource in s["resources"]]
        if len(occupied) != len(set(occupied)):
            continue
        drivers = dict(zip(outputs, placement, strict=True))
        paths = {}
        selected = set()
        for out, pos in drivers.items():
            pins = slots[pos]["pins"]
            final = pins["z"], out
            selected.add(final)
            for src, pin in (("a", "x"), ("b", "y")):
                first = src, pins[pin]
                selected.add(first)
                segments = [comb["source"]["PAD"]["drive"],
                            corner["switches"][edges[first]["name"]],
                            comb["pair"][pin]["z"],
                            corner["switches"].get(edges[final]["name"]),
                            comb["sink"]["receive"]["PAD"]]
                if None in segments:
                    paths[src, out] = None
                else:
                    early, late = map(sum, zip(*segments))
                    paths[src, out] = dict(setup=period - late, hold=early + output_min)
        used = sum(s["claims"]["tracks"] for s in active)
        used += sum(edges[k].get("claims", {}).get("tracks", 0) for k in selected)
        require(used <= capacity, "unexpected resource overflow")
        yield Choice(drivers, selected, used, Fraction(used, capacity), paths, references)


def physical(device, pins, bundle, image, choice):
    cells = json.loads((bundle / "circuit.json").read_text())["cells"]
    layout = json.loads((bundle / "layout.json").read_text())
    by_net = {}
    targets = {}
    for cell, loc in zip(cells, layout["sites"], strict=True):
        site = device["sites"][loc]
        kind = cell["kind"]
        if kind == "lut":
            pos = site["base"] // 8
            require(cell["params"] == [image[pos] >> (7 - i) & 1 for i in range(4)], cell)
            by_net[cell["outputs"]["O"]] = site["pins"]["z"]
            for key, pin in (("I0", "x"), ("I1", "y")):
                targets[site["pins"][pin]] = cell["inputs"][key]
        else:
            port = cell["name"]
            require(site["pad"] == pins[port], (site, port))
            if kind == "output":
                targets[site["pins"]["receive"]] = cell["inputs"]["I"]
            else:
                by_net[cell["outputs"]["O"]] = port
    expected = Counter(input=2, clock=1, output=len(choice.drivers), lut=len(set(choice.drivers.values())))
    require(Counter(c["kind"] for c in cells) == expected, "wrong physical cells")
    require({(by_net[n], wire) for wire, n in targets.items()} == choice.switches, "netlist differs")
    routed = []
    for net, steps in layout["routes"].items():
        for wire, index in steps:
            src = device["wires"][wire]
            edge = [e for e in device["switches"] if e["from"] == src][index]
            require(by_net[int(net)] == src, "route starts at wrong driver")
            routed.append((src, edge["to"]))
    require(Counter(routed) == Counter(choice.switches), "switches differ from image")
    return cells


def check_paths(analysis, cells, choice):
    corners = analysis["scenarios"]
    require(corners["status"] == "met", corners)
    measured = {}
    for row in corners["corners"]["bench"]["checks"]:
        start = cells[row["path"]["from"]]["name"]
        stop = cells[row["path"]["to"]]["name"]
        kind = row["check"]
        key = start, stop, kind
        require(key not in measured and row["endpoint"] == stop and row["clock"] == "clk"
                and row["launch_rising"] and row["capture_rising"] and row["missing"] is None
                and Fraction(row["reference_ps"]) == choice.references[kind], row)
        measured[key] = Fraction(row["slack_ps"])
    expected = {(src, out, kind): ps for (src, out), checks in choice.paths.items()
                for kind, ps in checks.items()}
    require(measured == expected, (measured, expected))


def selection(report, opt, source, candidates):
    require((report["opt"], report["source"], report["revision"]) == (opt, source, "xumi-profile-v1"),
            (opt, source, report))
    require(report["available"] == {"tracks": 100}, report["available"])
    rows = {row["occupied"]["tracks"]: row for row in report["candidates"]}
    require(len(rows) == len(report["candidates"]) == len(candidates), ("candidate set", opt, rows))
    eligible = []
    for choice in candidates:
        row = rows[choice.used]
        require(Fraction(row["area"]) == choice.area, row)
        slack = choice.slack()
        if slack is not None:
            require(Fraction(row["timing"]) == choice.timing(), row)
            actual = {tuple(json.loads(k)): Fraction(v) for k, v in row["slack_ps"].items()}
            expected = {("bench", "clk", dst, "I", kind, True, True): ps
                        for (dst, kind), ps in slack.items()}
            require(actual == expected, (actual, expected))
        if slack is None or min(slack.values()) < 0:
            require(row["rejected"] and row["score"] is None, row)
        else:
            require(not row["rejected"] and tuple(map(Fraction, row["score"])) == choice.score(opt), row)
            eligible.append(choice)
    eligible.sort(key=lambda c: (c.score(opt), max(c.area, c.timing()), c.area + c.timing()))
    first = eligible[0]
    second = eligible[1] if len(eligible) > 1 else None
    require(report["winner"] == rows[first.used]["key"]
            and report["runner_up"] == (rows[second.used]["key"] if second else None), report)
    if second:
        difference = report["winner_minus_runner_up"]["occupied"]
        require(difference == {"tracks": first.used - second.used}, difference)
    return first, second


def audit(work, bundle, case, opt, source, period, output_min):
    outputs = "q" if case == "lanes" else "qr"
    image = (bundle / "image.bit").read_bytes()
    drivers = decode(image, outputs)
    device = tomllib.loads((work / "device.toml").read_text())
    pins = json.loads((work / "pins.json").read_text())["pins"]
    report = json.loads((bundle / "report.json").read_text())
    require(report["implementation"] == "native" and report["pins"] == pins and report["seed"] == 1, report)
    if opt is None:
        require(report["timing"] == "not_verified", report)
        return dict(image=image.hex(), timing=report["timing"])
    alternatives = list(choices(device, outputs, period, output_min))
    observed, = [c for c in alternatives if c.drivers == drivers]
    cells = physical(device, pins, bundle, image, observed)
    check_paths(report["timing_analysis"], cells, observed)
    first, second = selection(report["optimization"], opt, source, alternatives)
    require(first == observed, (opt, first, observed))
    runner = second.used if second else None
    longest = period - min(c["setup"] for c in first.paths.values())
    if case == "fanout":
        shared = opt.startswith("area-") or opt == "balanced-1"
        expected = ("4f0000", 40, 800) if shared else ("004e4d", 60, 650)
        require((image.hex(), first.used, longest) == expected, (opt, expected))
    elif period == 1000 and not output_min and all(c.slack() for c in alternatives):
        require((drivers["q"], first.used, longest, runner) == LANES[opt], (opt, LANES[opt]))
    return dict(opt=opt, source=source, image=image.hex(), drivers=drivers, tracks=first.used,
                runner_tracks=runner, longest_ps=longest, slacks_ps={
                    f"{src}->{dst}": window for (src, dst), window in first.paths.items()})
