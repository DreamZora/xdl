"""Require stable active and inactive values and distinguish the ground source."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from coverage import candidates, free, records, reserve
from frames import check, parse
from readback import reject
from separate import window, extract
import sources
import tiles

GROUND = (0, 0, "gnd")


def geometry():
    _, profiles, locate, lut = tiles.derive()
    blocks, order, mask = window(locate, profiles)
    sources.codes(profiles)
    sources.extend(profiles)
    anchors, used = reserve(profiles, locate, lut)
    old = json.loads(Path("/profiles/inferred.json").read_bytes())
    check("e7" not in profiles and all(name != "e7" for name, _, _ in old), "previous E7")
    check(len(old) == 946, "prior field count")
    for _, delta, _ in old:
        used.update(base + delta for base in anchors)
    grid = {(x, y): locate(f"x{x}y{y}z0")[0] for x in range(1, 40)
            for y in range(1, 71) if tiles.tile(x, y)}
    check(len(grid) == 2450 and set(anchors) == set(grid.values()), "logic grid")
    return blocks, order, mask, grid, used


def observe(names, blocks, grid, stats):
    samples = defaultdict(list)
    cases = []
    for design in names:
        raw = b"".join(parse((Path("/images")/design).read_bytes(), design.split("/")[0]))
        active = {}
        for x, y, label, src in records(design, Counter()):
            if label != "e7":
                continue
            active[x,y] = src
            samples[src].append((design, (x,y), extract(raw, grid[x,y], blocks)))
        text = (Path("/plans")/design).read_text()
        declared = re.findall(r"^\s+x[^,;\s]+,x(\d+)y(\d+)\.e7;$", text, re.M)
        check(sum(tiles.tile(int(x), int(y)) for x,y in declared) == len(active), "multiple E7 inputs")
        cases.append((raw, active))
    stats.update(layouts=len(names), contacts=sum(map(len, samples.values())),
                 blocks=len(grid)*len(cases), sources=len(samples), ground=len(samples[GROUND]))
    return samples, cases


def idle_values(cases, grid, offsets):
    inactive = defaultdict(set)
    for raw, active in cases:
        for xy, base in grid.items():
            if xy in active:
                continue
            for delta in offsets:
                p = base + delta
                inactive[delta].add((raw[p//8] >> (7-p%8)) & 1)
    return inactive


def repeated(rows, minimum):
    return len({xy for _,xy,_ in rows}) >= minimum and len({name for name,_,_ in rows}) >= 2


def code(word, indexes):
    return tuple(word >> i & 1 for i in indexes)


def match(actual, expected):
    check(actual == expected, "code mismatch")


def save(name, value):
    with Path("/out", name).open("x") as stream:
        json.dump(value, stream)


def available(delta, grid, used):
    check(free(delta, grid.values(), used), "owner conflict")


def run(report):
    blocks, order, mask, grid, used = geometry()
    names = json.loads(Path("/files.json").read_bytes())
    verifying = Path("/candidate.json").exists()
    check(len(names) == len(set(names)) == (72 if verifying else 108), "layout count")
    check("yadan_blink/default-1" not in names, "target")
    samples, cases = observe(names, blocks, grid, report)
    report["faults"] = [reject("owner conflict", available, next(iter(used))-next(iter(grid.values())), grid, used)]
    if not verifying:
        stats = report["selection"] = Counter()
        found = list(candidates(samples, mask, order, stats))
        stats["discriminating"] = len(found)
        trial = {d for d,_ in found if free(d, grid.values(), used)}
        stats["reserved"] = len(found)-len(trial)
        inactive = idle_values(cases, grid, trial)
        stable = sorted(d for d in trial if len(inactive[d]) == 1)
        stats["unstable_idle"] = len(trial)-len(stable)
        owners = Counter(p+d for p in grid.values() for d in stable)
        offsets = [d for d in stable if all(owners[p+d] == 1 for p in grid.values())]
        stats["ambiguous"] = len(stable)-len(offsets)
        stats["retained"] = len(offsets)
        selected = [s for s, rows in samples.items() if repeated(rows, 3)]
        stats["sources"] = len(selected)
        indexes = [order.index(d) for d in offsets]
        codes = {s:code(samples[s][0][2], indexes) for s in selected}
        idle = tuple(next(iter(inactive[d])) for d in offsets)
        save("candidate.json", dict(files=names, offsets=offsets, idle=idle, codes=sorted(codes.items())))
    else:
        candidate = json.loads(Path("/candidate.json").read_bytes())
        check(len(candidate["files"]) == 108 and not set(names).intersection(candidate["files"]), "layout overlap")
        offsets = candidate["offsets"]
        indexes = [order.index(d) for d in offsets]
        for delta in offsets:
            available(delta, grid, used)
        inactive = idle_values(cases, grid, offsets)
        idle = tuple(candidate["idle"])
        check(all(inactive[d] == {level} for d,level in zip(offsets, idle, strict=True)), "idle change")
        codes = {tuple(k):tuple(v) for k,v in candidate["codes"]}
    report["bits"] = len(offsets)
    check(GROUND in codes and offsets, "no repeated ground code")
    checked = {}
    conflicts = 0
    count = 0
    for src, rows in samples.items():
        for _, _, word in rows:
            actual = code(word, indexes)
            if src != GROUND and actual == codes[GROUND]:
                conflicts += 1
            if src in codes:
                match(actual, codes[src])
        if src in codes and repeated(rows, 2 if verifying else 3):
            checked[src] = codes[src]
            count += len(rows)
    report.update(ground_idle=idle == codes[GROUND], conflicts=conflicts, contacts_checked=count,
                  repeated_sources=len(checked), absolute=count*len(offsets))
    check(not conflicts and idle != codes[GROUND], "ambiguous ground")
    check(GROUND in checked, "unseen ground")
    expected = codes[GROUND]
    bad = (1-expected[0], *expected[1:])
    wrong = next((c for k,c in codes.items() if k != GROUND), None)
    check(wrong is not None, "no alternative")
    report["faults"].extend([reject("code mismatch",match,bad,expected),
                             reject("code mismatch",match,wrong,expected)])
    match(code(samples[GROUND][0][2], indexes), expected)
    report["restored"] = True
    if verifying:
        check(len(checked) >= 2, "insufficient verification")
        save("inferred.json", [["e7", d, [[src, v[n]] for src, v in sorted(checked.items())]]
                               for n,d in enumerate(offsets)])


if __name__ == "__main__":
    report = {}
    try:
        run(report)
    finally:
        print(json.dumps(report, indent=2))
