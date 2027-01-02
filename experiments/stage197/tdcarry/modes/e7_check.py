"""Check what remains of the E7 ground code after mode edits isolate six bits."""
from collections import Counter
import json
from pathlib import Path
import re
import tomllib

from frames import check, parse
from pins import at, changes
from readback import payload, reject
from variants import BASIC, changed, body

GROUND = (0, 0, "gnd")


def output(name):
    return json.loads(Path("/"+name+".json").read_bytes())


def calibrate(fields, locate, observed, summary):
    origin = locate("x1y56z0")[0]
    codes = fields["3"]
    owners = {d:key for key, options in codes.items() for d, _ in next(iter(options.values()))}
    common = owners.keys() & observed
    names = Counter(owners[d] for d in common)
    check(names == dict(MODE=2, DEMUX0=1, DEMUX1=1, LSFXMUX0=1, LSFXMUX1=1), "wrong overlap")
    src = Path("/singles/base")
    base = payload((src/"design.bit").read_bytes())
    header = body((src/"check.pnl").read_text())
    trials = {"MODE":"RIPPLE", "DEMUX0":"E", "DEMUX1":"E", "LSFXMUX0":"SUM", "LSFXMUX1":"SUM"}
    witnessed = set()
    for key, option in trials.items():
        root = Path("/singles", key+"_"+option)
        expected = changed(header, "x1y56", 3, BASIC, {key:option})
        check(body((root/"check.pnl").read_text()) == expected, "other inputs moved")
        image = payload((root/"design.bit").read_bytes())
        moved = {p-origin for p in changes(image, base)}
        check(moved.isdisjoint(observed-common), "residual changed")
        witnessed.update(moved & common)
    check(witnessed == common, "confounding unresolved")
    summary.update(overlap=dict(names), single_edits=len(trials), changed_without_rerouting=len(witnessed))
    return common


def compare(owner, expected):
    check(owner == expected, "different assignment")


def intersection(summary, locate, code, shared):
    ties = tomllib.loads(Path("/ties.toml").read_text())
    extra = output("extra")
    overlap = 0
    for site in ties["sites"]:
        owner = site["name"]
        writes = {w["bit"]:int(w["value"]) for w in site.get("writes", [])}
        mode = dict(extra.get(owner, []))
        actual = mode.keys() & writes.keys()
        if owner not in ("segment1", "segment3", "segment5"):
            check(not actual, "overlap outside E7")
            continue
        base = locate(f"x{site['x']}y{site['y']}z0")[0]
        check(actual == {base+d for d in shared}, "unexpected selector")
        overlap += len(actual)
        for delta, value in code.items():
            compare(writes[base+delta], value)
            if delta in shared:
                compare(mode[base+delta], value)
    check(overlap == 18, "overlap count")
    summary.update(duplicate_positions=overlap, faults=[reject("different assignment", compare, 1, 0)])


def active(text):
    pattern = r"^\s+x(\d+)y(\d+)\.([^,;\s]+),x(\d+)y(\d+)\.e7;$"
    contacts = {}
    for sx, sy, label, x, y in re.findall(pattern, text, re.M):
        pos = int(x), int(y)
        check(pos not in contacts, "repeated E7")
        contacts[pos] = (int(sx)-int(x), int(sy)-int(y), label)
    return contacts


def scan(cases, grid, offsets, levels, idle):
    counts = Counter()
    observed = set()
    for name in cases:
        img = parse(Path("/samples", name+".bit").read_bytes(), name.split("/")[0])
        src = active(Path("/samples", name+".pnl").read_text())
        check(src.keys() <= grid.keys(), "unexpected E7")
        for pos, first in grid.items():
            code = tuple(at(img, first+d) for d in offsets)
            if pos not in src:
                counts["inactive"] += 1
                counts["wrong_idle"] += int(code != idle)
                continue
            source = src[pos]
            observed.add(source)
            counts["contacts"] += 1
            counts["ground"] += int(source == GROUND)
            counts["false_ground"] += int(code == levels[GROUND] and source != GROUND)
            if source in levels:
                counts["checked"] += 1
                counts["wrong"] += int(code != levels[source])
    counts.update(layouts=len(cases), sources=len(observed))
    return counts


def check_e7(summary, locate, fields):
    candidate = output("candidate")
    old = output("observed")
    check([d for name, d, _ in old if name == "e7"] == candidate["offsets"] and len(old) == 9, "training")
    observed = {d:dict((tuple(src), v) for src, v in code) for _, d, code in old}
    shared = calibrate(fields, locate, observed.keys(), summary)
    intersection(summary, locate, {d:values[GROUND] for d, values in observed.items()}, shared)
    indices = [i for i, d in enumerate(candidate["offsets"]) if d not in shared]
    remaining = [candidate["offsets"][i] for i in indices]
    codes = {tuple(key):tuple(raw[i] for i in indices) for key, raw in candidate["codes"]}
    idle = tuple(candidate["idle"][i] for i in indices)
    summary.update(retained=len(remaining), training_sources=len(codes), inactive_is_ground=idle == codes[GROUND])
    check(len(remaining) == len(set(codes.values())) == len(codes) == 3 and idle != codes[GROUND], "ambiguity")
    grid = {(x, y):locate(f"x{x}y{y}z0")[0] for x in range(1, 40) if x % 8 for y in range(1, 71)}
    check(len(grid) == 2450, "block count")
    check(set(output("middle")) == set(candidate["files"]) and
          not set(output("middle")).intersection(output("late")), "training and test sets")
    for group, size in (("middle", 108), ("late", 72)):
        cases = output(group)
        check(len(set(cases)) == len(cases) == size, "group size")
        summary[group] = scan(cases, grid, remaining, codes, idle)
    check(all(not summary[g][key] for g in ("middle", "late")
              for key in ("wrong_idle", "false_ground", "wrong")), "E7 ambiguity")
    with Path("/out/inferred.json").open("x") as stream:
        json.dump([old[i] for i in indices], stream)
