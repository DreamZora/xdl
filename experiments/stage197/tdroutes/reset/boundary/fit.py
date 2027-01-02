"""Predict routing field positions without using the target image."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

import check as reference
from frames import check, parse
from readback import reject
from predict import predictor
from trees import edges

SOURCE = "x40y13.q0"
TARGET = "x40y13.w6beg0"
ORIGIN = "x40y14.pad[3].di"
ROW = re.compile(r"x(\d+)y(\d+)\.(\w+)")
PIN = ("w6beg0", (0,0,"q0"))


def fields():
    profiles = defaultdict(dict)
    for name, offset, codes in json.loads(Path("/inferred.json").read_bytes()):
        for source, value in codes:
            profiles[name].setdefault(tuple(source), {})[offset] = value
    for name, source, code in json.loads(Path("/extended.json").read_bytes()):
        if name not in profiles:
            continue
        table = profiles[name]
        offsets = sorted(next(iter(table.values())))
        check(tuple(source) not in table, "duplicate source")
        table[tuple(source)] = dict(zip(offsets, code, strict=True))
    return profiles


def graph():
    forward = (SOURCE.replace(".", "_"), TARGET.replace(".", "_"))
    reverse = forward[::-1]
    links = Counter()
    with Path("/full.dmp").open() as stream:
        for line in stream:
            src, colon, row = line.partition(":")
            if colon and src in forward:
                links.update((src, dst) for dst in row.split() if dst in forward)

    def validate(entries):
        check(entries[forward] == 1 and entries[reverse] == 0, "directed adjacency")

    validate(links)
    reject("directed adjacency", validate, Counter({reverse: 1}))
    reject("directed adjacency", validate, links + Counter({forward: 1}))
    validate(links)
    return ["reversed", "parallel", "restored"]


def at(data, p):
    return data[p//8] >> (7-p%8) & 1


def store(name, contents):
    with Path("/out",name).open("x") as stream:
        json.dump(contents,stream)


def mask(bits):
    result = []
    while bits:
        end = bits.bit_length()-1
        result.append(1259*3904-1-end)
        bits ^= 1 << end
    return result


def collect(names, options, locate, report):
    images, records = [], defaultdict(int)
    sites = []
    all_data = defaultdict(list)
    check(len(names) == len(set(names)) and not any(n.startswith("yadan_blink/") and n.endswith("-1") for n in names),
          "target overlap")
    for i, name in enumerate(names):
        text = Path("/"+name+".pnl").read_text()
        wires = edges(text)
        check(wires.count((ORIGIN,SOURCE)) == 1 and "LOCATION:P50" in text, "P50")
        image = b"".join(parse(Path("/"+name+".bit").read_bytes(),name.split("/")[0]))
        active = (SOURCE,TARGET) in wires
        seen = set()
        direct = set()
        for src, dst in wires:
            if not dst.endswith(".w6beg0"):
                continue
            node = ROW.fullmatch(dst)
            x, y = int(node[1]), int(node[2])
            if x % 8 and 1 <= y <= 70:
                seen.add((x,y))
                if src == f"x{x}y{y}.q0":
                    direct.add((x,y))
        sites.append((seen,direct))
        images.append((active, image))
        for src, dst in wires:
            records[src,dst] |= 1 << i
            a, b = ROW.fullmatch(src), ROW.fullmatch(dst)
            if not a or not b or b[1] != "40" or not re.fullmatch("[ewns][126]beg[0-9]+", b[3]):
                continue
            x,y,label = int(b[1]),int(b[2]),b[3]
            key = int(a[1])-x, int(a[2])-y, a[3]
            row = options.get(label,{}).get(key)
            if row and any(row.values()) and sum(v == row for v in options[label].values()) == 1:
                base = locate(f"x{x}y{y}z0")[0]
                all_data[label,key,y].append((i, {base+d:level for d,level in row.items()}))
    usage = records[SOURCE,TARGET]
    active = usage.bit_count()
    report.update(layouts=len(names), enabled=active, inactive=len(names)-active,
                  coactive=sum(v == usage for v in records.values())-1,
                  coactive_destinations=len({dst for (src,dst),v in records.items() if v == usage})-1,
                  known_choices=len(all_data), observed=sum(map(len,all_data.values())))
    check(active and len(images)>active, "comparison absent")
    store("coactive.json", [key for key, v in records.items() if v == usage])
    return images, all_data, sites


def scan(images, observations, locate, report):
    positive = negative = (1<<(1259*3904))-1
    for active, image in images:
        bits = int.from_bytes(image,"big")
        positive &= bits if active else ~bits
        negative &= ~bits if active else bits
    result = dict(positive=mask(positive),negative=mask(negative))
    report.update(positive=len(result["positive"]),negative=len(result["negative"]))
    start = locate("x1y56z0")[0]
    cols = abs(locate("x2y56z0")[0] - start) // 3904
    rows = abs(locate("x1y55z0")[0] - start)
    offsets = [i*3904+j for i in range(-cols,cols+1) for j in range(-rows,rows+1)]
    # Exclude the target wire when estimating the right-hand column.
    others = [(i, p, v) for key, matches in observations.items() if key[:2] != PIN
              for i, fields in matches for p,v in fields.items()]
    limit = 1259*3904
    best = len(others)
    shifts = []
    for shift in offsets:
        wrong = 0
        for i,p,v in others:
            if not 0 <= p+shift < limit or at(images[i][1],p+shift) != v:
                wrong += 1
                if wrong > best:
                    break
        if wrong == best:
            shifts.append(shift)
        elif wrong < best:
            best = wrong
            shifts = [shift]
    report.update(samples=len(others), searched=len(offsets), minimum_errors=best, best=len(shifts))
    result.update(shifts=shifts)
    return result


def main(report):
    names = json.loads(Path("/cases.json").read_bytes())
    check(len(names) == (114 if Path("/candidate.json").exists() else 116), "missing designs")
    profiles = fields()
    report["direction"] = graph()
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    images, observations, sites = collect(names, profiles, locate, report)
    if Path("/candidate.json").exists():
        from review import verify
        verify(SOURCE, TARGET, images, sites, json.loads(Path("/candidate.json").read_bytes()), observations, profiles, locate, report)
        return
    info = scan(images, observations, locate, report)
    check(report["coactive"] == 0 and report["minimum_errors"] == 0 and
          report["best"] == 1 and not info["negative"], "unstable calibration")
    store("candidate.json", info)


if __name__ == "__main__":
    result = {}
    try:
        main(result)
    finally:
        print(json.dumps(result, indent=2))
