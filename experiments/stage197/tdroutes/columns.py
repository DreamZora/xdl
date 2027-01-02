"""Check whether observed routing bits translate into non-logic columns."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

import coverage
from frames import check, parse
import pins
import sources
import tiles


def eligible(profiles):
    return {name:{k:v for k,v in choices.items() if any(v.values())
                  and sum(w == v for w in choices.values()) == 1}
            for name,choices in profiles.items() if re.fullmatch(r"[nesw][12]beg\d+",name)}


def plans(group, options, locate, stats):
    for design in group:
        text = (Path("/plans")/design).read_text()
        incoming = {}
        for a,b in re.findall(r"^\s+(x[^,;\s]+),(x[^;\s]+);$",text,re.M):
            x,y,dst = tiles.split(b.replace(".","_",1))
            if x not in (8,16,24,32) or not 1 <= y <= 70 or not re.fullmatch(r"[nesw][12]beg\d+",dst):
                continue
            p,q,src = tiles.split(a.replace(".","_",1))
            check((x,y,dst) not in incoming,"duplicate destination")
            incoming[x,y,dst] = (p-x,q-y,src)
        query = []
        for (x,y,dst),src in sorted(incoming.items()):
            stats["total"] += 1
            if src not in options.get(dst,{}):
                stats["unknown"] += 1
                continue
            values = options[dst][src]
            base = locate(f"x{x}y{y}z0")[0]
            stats["matched_source"] += 1
            stats["bits"] += len(values)
            query.append((x,dst,{base+p:v for p,v in values.items()}))
        yield design, query


def geometry(locate):
    start = locate("x1y56z0")[0]
    cols = abs(locate("x2y56z0")[0]-start)
    rows = abs(locate("x1y55z0")[0]-start)
    check(cols%3904==0 and 0<rows<3904, "pitches")
    for i in range(-cols//3904,cols//3904+1):
        for j in range(-rows,rows+1):
            yield i*3904+j


def validate_shift(profiles, options, offset, locate, lut):
    # Protect LUTs, controls and observed PLB fields before allowing
    # any special column selector to become a production candidate.
    anchors, reserved = coverage.reserve({k:v for k,v in profiles.items() if k in
        {"a0","b0","c0","d0","local0","local1","local2","local3","s1beg0","s1beg3"}}, locate, lut)
    extra = {d for _,d,_ in json.loads(Path("/inferred.json").read_bytes())}
    reserved.update(b+d for b in anchors for d in extra)
    deltas = {d for choices in options.values() for code in choices.values() for d in code}
    proposed = [locate(f"x{x}y{y}z0")[0]+offset+d for x in (8,16,24,32) for y in range(1,71) for d in deltas]
    return dict(overlap=len(set(proposed)&reserved), duplicates=len(proposed)-len(set(proposed)),
                outside=sum(not 0<=v<1259*3904 for v in proposed))


def fit(groups, profiles, locate, lut):
    stats = Counter()
    options = eligible(profiles)
    samples = defaultdict(list)
    for design, query in plans(groups["training"], options, locate, stats):
        if not query:
            continue
        image = b"".join(parse((Path("/images")/design).read_bytes(),design.split("/")[0]))
        for x,_,values in query:
            samples[x].extend((image,p,v) for p,v in values.items())
    offsets = list(geometry(locate))
    def score(data, shift):
        return sum(not (0<=p+shift<len(image)*8) or
                   (image[(p+shift)//8] >> (7-(p+shift)%8)) & 1 != expected for image,p,expected in data)
    windows = {str(x):data for x,data in sorted(samples.items())}
    windows["combined"] = [row for data in samples.values() for row in data]
    summary = dict(calibration=stats, alignments=len(offsets), groups={})
    for key,data in windows.items():
        scored = {shift:score(data,shift) for shift in offsets}
        fewest = min(scored.values())
        candidates = [s for s,n in scored.items() if n==fewest]
        summary["groups"][key] = dict(count=len(data), wrong_unshifted=scored[0],
                                        minimum_errors=fewest, candidates=len(candidates))
        if key == "combined" and not fewest and len(candidates)==1:
            shift, = candidates
            bounds = validate_shift(profiles, options, shift, locate, lut)
            summary["bounds"] = bounds
            if not any(bounds.values()):
                with Path("/model/alignment.json").open("x") as f:
                    json.dump(dict(shift=shift),f)
            summary["adjacent_bit_errors"] = score(data,shift+1)
            summary["adjacent_frame_errors"] = score(data,shift+3904)
    return summary


def predict(groups,profiles,locate):
    shift = json.loads(Path("/alignment.json").read_bytes())["shift"]
    options = eligible(profiles)
    report = {}
    for group, names in groups.items():
        counts = report[group] = Counter()
        for design, choices in plans(names, options, locate, counts):
            query = []
            used = set()
            for column, name, fields in choices:
                counts[f"x{column}"] += 1
                positions = sorted(fields)
                check(used.isdisjoint(positions), "duplicate address")
                used.update(positions)
                expected = [fields[p] for p in positions]
                values = [[v[k] for k in sorted(v)] for v in profiles[name].values()]
                check(values.count(expected) == 1, "nonunique")
                other = next(v for v in values if v != expected)
                query.append((name,"added",[p+shift for p in positions],expected,1,other))
            counts["observed" if query else "empty"] += 1
            with (Path("/predict")/(design.replace("/", "-")+".json")).open("x") as f:
                json.dump(query,f)
    return report


def main():
    groups = json.loads(Path("/cases.json").read_bytes())
    if Path("/inspect").exists():
        print(json.dumps(coverage.verify(groups),indent=2))
        return
    _, profiles, locate, lut = tiles.derive()
    sources.codes(profiles)
    sources.extend(profiles)
    for name,d,rows in json.loads(Path("/inferred.json").read_bytes()):
        for src,v in rows:
            profiles[name].setdefault(tuple(src), {})[d] = v
    if Path("/model").exists():
        result = fit(groups,profiles,locate,lut)
    else:
        result = predict(groups,profiles,locate)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
