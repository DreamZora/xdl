"""Identify routes that cross the edge from actual drivers, not position guesses."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys
import tomllib

import conductors
from frames import check
import gaps
import paths
from trees import edges
from tiles import split, tile


def survey(report):
    profiles, locate = gaps.install()
    before = tomllib.loads(Path("/before/device.toml").read_text())
    text = Path("/divider.pnl").read_text()
    first, _ = paths.analyze(before, text, profiles, locate, True)
    final, stats = paths.extend(before, text, profiles, locate, first)
    check(len(final["paths"]) == 73, "prior size")
    missing = final["target"].keys() - final["paths"].keys()
    nets = [[(a.replace(".","_",1), b.replace(".","_",1)) for a,b in edges(block)]
            for block in text.split("\n\tnet ")[1:]]
    targets = {b for net in nets for a,b in net}
    graph = defaultdict(list)
    nodes = set()
    with Path("/full.dmp").open() as file:
        for line in file:
            src, sep, tail = line.partition(":")
            if src.startswith("x") and sep:
                nodes.add(src)
                for dst in tail.split():
                    if dst in targets:
                        graph[dst].append(src)
    found = {}
    for terminal in sorted(missing):
        net, = [net for net in nets if terminal in {b for _,b in net}]
        raw = {b:a for a,b in net}
        path = []
        current = terminal
        while current not in final["signals"]:
            a = raw[current]
            x,y,name = split(current)
            u,v,alias = split(a)
            key = u-x, v-y, alias
            choices = conductors.possible(a,raw.keys(),nodes,graph[current])
            if current in final["passes"]:
                choices = [a]
                result = "pass"
            elif len(choices) != 1:
                result = "ambiguous"
            elif key not in profiles.get(name, {}):
                result = "unknown"
            elif sum(v == profiles[name][key] for v in profiles[name].values()) != 1:
                result = "duplicate"
            else:
                result = "known"
            if not tile(x,y):
                result = "outside-"+result
            path.append((current, a, choices, result))
            if len(choices) != 1:
                break
            current = choices[0]
        if any(row[3].startswith("outside") for row in path):
            found[terminal] = path
    report["first_outside"] = sum(next(row[3] for row in p if row[3] != "known").startswith("outside") for p in found.values())
    report["matches"] = len(found)
    report["paths"] = [[s[3] for s in p] for p in found.values()]
    for group in ("plans","extra","challenge"):
        counts = Counter()
        files = sorted(Path("/"+group).glob("*/*"))
        for file in files:
            for src,dst in edges(file.read_text()):
                x,y,name = split(dst.replace(".","_",1))
                if y != 0 or not re.fullmatch("[nsew][126]beg[0-9]",name):
                    continue
                u,v,label = split(src.replace(".","_",1))
                counts[name,label] += 1
        with Path("/out",group+".json").open("x") as file:
            json.dump([[a,b,n] for (a,b),n in sorted(counts.items())],file)
        report[group] = dict(files=len(files), total=sum(counts.values()), pairs=len(counts))
    with Path("/out/paths.json").open("x") as file:
        json.dump(dict(routes=found, options={name:[[key, list(v.values())] for key,v in m.items()]
            for name,m in profiles.items() if re.fullmatch("[nsew][126]beg[0-9]",name)}),file)


def records(tag, stats):
    from frames import parse
    files = sorted(Path("/"+tag).glob("*/*"))
    check(len(files) == (108 if tag == "extra" else 72), "case count")
    stats["files"] = len(files)
    for file in files:
        uses = {}
        for a,b in edges(file.read_text()):
            x,y,name = split(b.replace(".","_",1))
            if y != 0 or not re.fullmatch("[nsew][126]beg[0-9]",name):
                continue
            stats["total"] += 1
            if not tile(x,1):
                stats["not_regular"] += 1
                continue
            sx,sy,src = split(a.replace(".","_",1))
            check((x,name) not in uses, "duplicate edge destination")
            uses[x,name] = (sx-x,sy,src)
        if uses:
            data = b"".join(parse((Path("/images")/file.parent.name/file.name).read_bytes(),file.parent.name))
            stats["nonempty"] += 1
            yield file, uses, data


def learn(report):
    import columns
    from learn import extend
    profiles, locate = gaps.install()
    extend(profiles)
    options = columns.eligible(profiles)
    positions = list(columns.geometry(locate))
    stats = report["calibration"] = Counter()
    samples = []
    raw = defaultdict(list)
    for file, uses, data in records("extra",stats):
        samples.append((file,uses,data))
        for (x,name),src in uses.items():
            if src not in options.get(name,{}):
                stats["missing"] += 1
                continue
            stats["known"] += 1
            base = locate(f"x{x}y0z0")[0]
            raw[name].extend((data,base+k,v) for k,v in options[name][src].items())
    def compare(rows):
        def score(offset):
            return sum(not (0 <= p+offset < len(data)*8)
                       or (data[(p+offset)//8] >> (7-(p+offset)%8)) & 1 != v
                       for data,p,v in rows)
        scores = {p:score(p) for p in positions}
        minimum = min(scores.values())
        best = [p for p,v in scores.items() if v == minimum]
        return dict(bits=len(rows), raw=scores[0], minimum=minimum, candidates=len(best)),best
    counts = report["per_destination"] = []
    detail = {}
    for name,rows in sorted(raw.items()):
        summary,picks = compare(rows)
        counts.append(summary)
        detail[name] = [summary,picks[:5]]
    total,picks = compare([item for rows in raw.values() for item in rows])
    detail["full"] = [total,picks[:5]]
    report["all"] = total
    report["shifts"] = len(positions)
    with Path("/out/choices.json").open("x") as out:
        json.dump(detail,out)


if __name__ == "__main__":
    report = {}
    try:
        {"survey":survey, "learn":learn}[sys.argv[1]](report)
    finally:
        print(json.dumps(report,indent=2))
