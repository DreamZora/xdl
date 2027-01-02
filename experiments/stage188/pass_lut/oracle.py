"""Exhaust the three-site diagram without inspecting the producer's graph or layout."""
from binascii import crc_hqx
from collections import Counter
from fractions import Fraction
from itertools import product
import json

from experiments.stage175.native.verify import require
from experiments.stage185.hardware.audit import Choice, check_paths

# Early and late I/O budgets are independent of the reported corner.
PADS = {"clk": "1", "a": "2", "b": "3", "tap_a": "4", "tap_b": "5", "q": "6"}
WINNERS = {
    "area-3": "BDD", "area-2": "BDD", "area-1": "BPD",
    "balanced-1": "CPP", "balanced-2": "BPD", "balanced-3": "BPD",
    "timing-1": "CPP", "timing-2": "CPP", "timing-3": "CPP",
}


def pools(code):
    site, a, b = code
    return dict(A=int(site == "A") + (a == "P"), B=int(site == "B") + (b == "P"),
                C=int(site == "C"))


def routes(code):
    selected = {"q": ["result"]}
    for pin, mode in zip("ab", code[1:], strict=True):
        trunk = "direct" if mode == "D" else "pass"
        selected[pin] = sorted(f"{pin}_{suffix}" for suffix in (trunk, "tap", "logic"))
    return selected


def choices(period):
    for site, a, b in product("ABC", "DP", "DP"):
        code = site + a + b
        if max(pools(code).values()) > 1:
            continue
        paths = {}
        for pin, trunk in (("a", 100 if a == "P" else 830), ("b", 110 if b == "P" else 475)):
            paths[pin, "q"] = dict(setup=period - 40 - trunk - dict(A=80, B=30, C=165)[site], hold=35)
            paths[pin, "tap_"+pin] = dict(setup=period - 30 - trunk, hold=20)
        count = sum(pools(code).values())
        yield code, Choice({}, set(), count, Fraction(count+3, 6), paths, dict(hold=5, setup=period))


def decode(image, operation):
    """Start with the binary image; unused physical table inputs can take any level."""
    require(len(image) == 10, "image size")
    require(crc_hqx(image[:8], 0xffff) == int.from_bytes(image[8:], "big"), "CRC")
    a, b = (image[6] >> i & 3 for i in (0, 2))
    require(a in (1, 2) and b in (1, 2), "trunk drivers")
    require(image[6] & 240 == 240 and image[7] & 1 and image[7] < 16, "branches")
    mask = image[7] >> 1
    require(mask in (1, 2, 4), "logic selector")
    site = "ABC"[mask.bit_length()-1]
    code = site + ("D" if a == 1 else "P") + ("D" if b == 1 else "P")
    require(max(pools(code).values()) == 1, "double occupation")
    words = {s: int.from_bytes(image[i:i+2], "little") for s, i in zip("ABC", (0, 2, 4), strict=True)}
    for name, used in pools(code).items():
        require(used or not words[name], "unused table")
    # Four data combinations, three independent spare inputs per pass and
    # two spare inputs on the main table. Taps make both trunks observable.
    for x, y, spare_a, spare_b, high in product(range(2), range(2), range(8), range(8), range(4)):
        left = x if a == 1 else words["A"] >> (x + 2*spare_a) & 1
        right = y if b == 1 else words["B"] >> (8*y + spare_b) & 1
        require(left == x, "a truth")
        require(right == y, "b truth")
        q = words[site] >> (left + 2*right + 4*high) & 1
        require(q == (x ^ y if operation == "xor" else x & y), "logic truth")
    return code


def identify(row):
    _, locations, paths = json.loads(row["key"])
    site, = set(locations) & set("ABC")
    names = [name for _, edges in paths for name in edges]
    code = site + "".join("P" if pin+"_pass" in names else "D" for pin in "ab")
    require(Counter(names) == Counter(name for edges in routes(code).values() for name in edges),
            ("candidate branches", names))
    require(row["occupied"] == pools(code), "occupancy")
    return code


def ranking(report, profile, period):
    require(report["profile"] == profile and report["layouts_exhaustive"], "incomplete search")
    require(report["available"] == {"A": 1, "B": 1, "C": 1}, "capacity")
    options = dict(choices(period))
    rows = {identify(row): row for row in report["candidates"]}
    require(rows.keys() == options.keys() and len(report["candidates"]) == 8, ("candidates", rows.keys()))
    feasible = []
    for code, option in options.items():
        row = rows[code]
        require(Fraction(row["area"]) == option.area and Fraction(row["timing"]) == option.timing(),
                ("cost", code, row))
        expected = {("bench", "clk", dst, "I", kind, True, True): ps
                    for (dst, kind), ps in option.slack().items()}
        observed = {tuple(json.loads(k)): Fraction(v) for k, v in row["slack_ps"].items()}
        require(observed == expected, ("timing", code, observed, expected))
        if min(expected.values()) < 0:
            require(row["score"] is None and row["rejected"], ("missed violation", code))
        else:
            require(not row["rejected"] and tuple(map(Fraction, row["score"])) == option.score(profile),
                    ("ranking", code, row))
            feasible.append(code)
    frontier = []
    for code in feasible:
        current = options[code]
        better = [other for other in feasible
                  if options[other].area <= current.area and options[other].timing() <= current.timing()
                  and (options[other].area < current.area or options[other].timing() < current.timing())]
        if better:
            require(rows[code]["dominated_by"] in {rows[c]["key"] for c in better}, ("dominance", code))
        else:
            require(rows[code]["dominated_by"] is None, ("missing frontier", code))
            frontier.append(code)
    frontier.sort(key=lambda code: options[code].score(profile))
    for key, index in (("winner", 0), ("runner_up", 1)):
        expected = rows[frontier[index]]["key"] if index < len(frontier) else None
        require(report[key] == expected, (key, frontier, report[key]))
    if frontier:
        require(frontier[0] == (WINNERS[profile] if period == 1000 else "CPP"), ("hand check", frontier))
    return frontier


def check_delivery(files, report, period, profile, operation):
    code = decode(files["image.bit"], operation)
    require((report["pins"], report["seed"], report["switches"]) == (PADS, 1, 7), "physical interface")
    opt = report["optimization"]
    require((opt["opt"], opt["source"]) == (profile, "cli"), "profile selection")
    frontier = ranking(opt, profile, period)
    require(code == frontier[0], ("wrong delivery", code, frontier))

    layout = json.loads(files["layout.json"])
    cells = json.loads(files["circuit.json"])["cells"]
    bindings = report["device_bindings"]
    stations = [bindings["sites"][s]["name"] for s in layout["sites"]]
    require(Counter(stations) == Counter([*PADS, code[0]]), "placement")
    ports = {cell["name"]: cell for cell in cells if cell["kind"] != "lut"}
    require(ports.keys() == PADS.keys(), "ports")
    for cell, station in zip(cells, stations, strict=True):
        require(station == (code[0] if cell["kind"] == "lut" else cell["name"]), "wrong site")
    logic, = [cell for cell in cells if cell["kind"] == "lut"]
    nets = {p: ports[p]["outputs"]["O"] for p in "ab"}
    require(logic["inputs"] == {"I0": nets["a"], "I1": nets["b"]}, "table terminals")
    nets["q"] = logic["outputs"]["O"]
    indexes = {(s["from"], s["index"]): s["name"] for s in bindings["switches"]}
    for pin, names in routes(code).items():
        route = layout["routes"][str(nets[pin])]
        sink = "q" if pin == "q" else "tap_"+pin
        require(ports[sink]["inputs"]["I"] == nets[pin], "wrong receiver")
        require(sorted(indexes[tuple(h)] for h in route) == names, ("shared route", pin, route))
    position = "ABC".index(code[0]) * 16
    image = int.from_bytes(files["image.bit"][:6], "little")
    require(logic["params"] == [image >> (position+i) & 1 for i in range(16)], "logical rows")
    choice = dict(choices(period))[code]
    check_paths(report["timing_analysis"], cells, choice)
    return dict(code=code, frontier=frontier, occupied=pools(code), area=str(choice.area),
                timing=str(choice.timing()), image=files["image.bit"].hex(), vectors=1024)
