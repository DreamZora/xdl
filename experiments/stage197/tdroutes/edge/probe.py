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


def trace(report):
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
    report["first_outside"] = sum(next(row[3] for row in p if row[3] != "known").startswith("outside")
                                  for p in found.values())
    report["matches"] = len(found)
    report["paths"] = [[s[3] for s in p] for p in found.values()]
    return before, final, profiles, locate, found, graph


def survey(report):
    _, _, profiles, _, found, _ = trace(report)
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

    raw = defaultdict(list)
    for _, uses, data in records("extra",stats):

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


def codes(report):
    from columns import eligible
    from learn import extend

    profiles, locate = gaps.install()
    extend(profiles)
    options = eligible(profiles)
    review = Path("/candidates.json").exists()
    if review:
        frozen = json.loads(Path("/candidates.json").read_bytes())
    else:
        frozen = None
    expected = report["known"] = Counter()
    series = defaultdict(list)
    idle = defaultdict(set)
    positions = [x for x in range(1,40) if tile(x,1)]
    targets = {name: sorted(next(iter(profiles[name].values()))) for name in options if options[name]}
    for file, uses, image in records("challenge" if review else "extra", expected):
        def value(p):
            check(0 <= p < len(image)*8, "address bounds")
            return image[p//8] >> (7-p%8) & 1
        for x in positions:
            base = locate(f"x{x}y0z0")[0]
            for name,addrs in targets.items():
                values = tuple(value(base+k) for k in addrs)
                if (x,name) not in uses:
                    idle[name].add(values)
                    continue
                src = uses[x,name]
                series[name,src].append((str(file),x,values))
                if src in options[name]:
                    for k, v in options[name][src].items():
                        expected["bits"] += 1
                        expected["wrong"] += v != value(base+k)
                        expected["off_by_one"] += v != value(base+k+1)
                        expected["off_by_frame"] += v != value(base+k+3904)
                    expected["matches"] += 1
                else:
                    expected["unknown"] += 1
    candidates = []
    info = []
    counts = report["scope"] = Counter()
    for (name,src), rows in sorted(series.items()):
        possible = set(vals for _,_,vals in rows)
        sites = set(x for _,x,_ in rows)
        files = set(f for f,_,_ in rows)
        reason = "repeat"
        data = list(rows[0][2])
        if len(possible)>1:
            reason = "varies"
        elif not any(data) or rows[0][2] in idle[name]:
            reason = "idle"
        elif src in profiles[name] and [profiles[name][src][p] for p in targets[name]] != data:
            reason = "old-mismatch"
        elif not review and (len(sites)<2 or len(files)<2):
            reason = "few"
        elif review and [name,list(src),data] not in frozen:
            reason = "unseen"
        counts[reason] += 1
        if reason == "repeat":
            candidates.append([name,src,data])
        info.append([name,src,reason,data,sorted(sites),len(files),len(rows),len(idle[name])])
    for file,data in [("fields",candidates),("detail",info)]:
        with Path("/out",file+".json").open("x") as stream:
            json.dump(data,stream)
    check(expected["wrong"] == 0 and expected["off_by_one"] and expected["off_by_frame"], "edge displacement")


if __name__ == "__main__":
    report = {}
    try:
        import edge
        if sys.argv[1] == "prepare":
            edge.prepare(report, *trace(report))
        elif sys.argv[1] == "compare":
            edge.compare(report, *trace(report))
        else:
            {"survey":survey, "learn":learn, "codes":codes, "check":codes}[sys.argv[1]](report)
    finally:
        print(json.dumps(report,indent=2))
