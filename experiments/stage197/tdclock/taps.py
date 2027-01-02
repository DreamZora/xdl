"""Predict individual half-tile tap fields before mounting any test images."""
from collections import Counter
from pathlib import Path
import json
import re

import coverage
import mesh
import pins
import sources
import tiles
import transport
import trees
from frames import check, parse
from readback import payload, reject


def calibration(report):
    _, profiles, locate, lut = tiles.derive()
    sources.codes(profiles)
    sources.extend(profiles)
    anchors, reserved = coverage.reserve(profiles, locate, lut)
    candidates = []
    for tile in sorted(Path("/samples").iterdir()):
        groups = mesh.responses(tile.name)
        base = locate(tile.name+"z0")[0]
        candidates.append([{p-base: v for p, v in groups[i]} for i in (5, 6)])
    report["calibration"] = dict(positions=len(candidates),
                                 identical=[all(item[i] == candidates[0][i] for item in candidates)
                                            for i in range(2)])
    check(len(candidates) == 3 and all(report["calibration"]["identical"]), "tap relocation")
    taps = candidates[0]
    positions = {base+p for base in anchors for half in taps for p in half}
    report["locations"] = dict(points=len(positions), prior=len(positions & reserved))
    check(len(positions) == 2450*8 and min(positions) >= 0 and max(positions) < 4915136
          and positions.isdisjoint(reserved), "clock occupancy")
    overlaps = Counter()
    extra = json.loads(Path("/profiles/inferred.json").read_bytes())
    for name, offset, choices in extra:
        overlaps[name] += sum(b+offset in positions for b in anchors)
        for key, value in choices:
            profiles[name].setdefault(tuple(key), {})[offset] = value
    report["same_locations"] = +overlaps
    return profiles, locate, taps


def requests(text, board, profiles, locate, taps, stats):
    rows, terminals, _ = trees.endpoints(text, board)
    paths = trees.connect(rows, terminals)
    stats["files"] += 1
    selected = {}
    for terminal, route in paths.items():
        rail = trees.track(route)
        check(rail == ("3" if board else "0"), "track")
        if ".pad[" in terminal:
            stats["io"] += 1
            continue
        tile, z = re.fullmatch(r"(x\d+y\d+)\.slice\[([0-3])\].clk", terminal).groups()
        half = int(z)//2
        check(route[-4:-1] == (tile+".gclk"+rail, tile+".clk"+str(half), tile+".clk_s"+z), "tap path")
        stats["terminals"] += 1
        check(selected.setdefault((tile, half), rail) == rail, "different drivers")
    result = []
    for (tile, half), rail in sorted(selected.items()):
        base = locate(tile+"z0")[0]
        old = locate(tile+"z0", former=True)[0]
        name = "clk"+str(half)
        prior = profiles.get(name, {}).get((0, 0, "gclk"+rail))
        code = {p: level ^ (rail == "3") for p, level in taps[half].items()}
        status = "new" if prior is None else "repeated"
        if prior is not None:
            check(all(prior[p] == code[p] for p in code.keys() & prior.keys()), "old tap code")
            stats["repeated_bits"] += len(code.keys() & prior.keys())
        stats[status] += 1
        stats["ml"[half]] += 1
        stats["tap_bits"] += len(code)
        stats["moved"] += old != base
        # On the wrong half of the tile, use the same rail's companion code.
        opposite = [[base+p, level ^ (rail == "3")] for p, level in taps[1-half].items()]
        result.append([tile, half, status, [[base+p, v] for p, v in code.items()], old-base, opposite])
    return result


def prepare(boards, buffers, report):
    profiles, locate, taps = calibration(report)
    for label, names in (("boards", boards), ("buffers", buffers)):
        stats = report[label] = Counter()
        folder = Path("/plans" if label == "boards" else "/buffers")
        for i, name in enumerate(names):
            query = requests((folder/name).read_text(), label == "boards", profiles, locate, taps, stats)
            with Path("/predict", f"{label}-{i}.json").open("x") as stream:
                json.dump(query, stream)
        check(stats["terminals"] == (4250 if label == "boards" else 40), "clock terminals")


def match(data, points):
    check(len(points) == 4, "tap width")
    check(all(pins.at(data, p) == v for p, v in points), "tap code")


def audit(boards, buffers, report):
    template = transport.template((Path("/images")/boards[0]).read_bytes())
    for label, names in (("boards", boards), ("buffers", buffers)):
        stats = report[label] = Counter(bits=0, wrong=0)
        for i, name in enumerate(names):
            samples = json.loads(Path("/predict", f"{label}-{i}.json").read_bytes())
            project = name.split("/")[0]
            board = label == "boards"
            raw = (Path("/images" if board else "/controls-bit")/name).read_bytes()
            data = parse(raw, project) if board else payload(raw)
            inspected = []
            for tile, half, status, points, shift, other in samples:
                actual = [(p, v, pins.at(data, p)) for p, v in points]
                inspected.extend(actual)
                stats["bits"] += len(points)
                wrong = sum(a != v for _, v, a in actual)
                stats["wrong"] += wrong
                if wrong:
                    report.setdefault("first_"+label, dict(design=name, tile=tile, half=half, wrong=wrong))
                    stats[status+"_failed"] += 1
                    continue
                stats[status+"_passed"] += 1
                stats["wrong_rail_errors"] += sum(a != 1-v for _, v, a in actual)
                stats["wrong_half_errors"] += sum(pins.at(data, p) != v for p, v in other)
                if shift:
                    stats["old_boundary_errors"] += sum(pins.at(data, p+shift) != v for p, v in points)
                if "negative" not in report:
                    report["negative"] = [reject("tap width", match, data, points[:-1]),
                                          reject("tap code", match, data, [(p, 1-v) for p, v in points])]
                    match(data, points)
            if board:
                top = "yadan_blink" if project == "hand_blink" else project
                with Path("/inspect", f"{i}.json").open("x") as stream:
                    json.dump(inspected, stream)
                def envelope(file, target):
                    with Path("/inspect", file).open("x") as stream:
                        stream.write(Path("/part").read_text()+"\n"+transport.envelope(raw, template, target))
                envelope(f"{i}.toml", top)
                if project == "hand_blink" and not Path("/inspect/wrong-top.toml").exists():
                    envelope("wrong-top.toml", project)


if __name__ == "__main__":
    groups = json.loads(Path("/cases.json").read_bytes())
    boards = [name for group in groups.values() for name in group]
    buffers = sorted(str(p.relative_to("/buffers")) for p in Path("/buffers").glob("*/*"))
    check((len(boards), len(buffers)) == (156, 40), "design inventory")
    report = {}
    try:
        (audit if Path("/images").exists() else prepare)(boards, buffers, report)
    finally:
        print(json.dumps(report, indent=2))
