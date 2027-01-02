"""Only independently observed direction and position evidence can resolve a turn."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys

from frames import check, parse
from tiles import split, tile
from pins import at
from trees import edges


def read(label):
    return json.loads(Path(label).read_bytes())


def save(label, data):
    with Path("/out", label+".json").open("x") as dst:
        json.dump(data,dst)


def lookup():
    import gaps
    from learn import extend
    profiles, locate = gaps.install()
    extend(profiles)
    return profiles, locate


def short(profiles, locate, result):
    from edge import extra_fields
    rows = [{(name,tuple(src)):values for name,src,*values in read("/"+label+".json")}
            for label in ("codes", "review")]
    first = (0,0,"s1end1")
    points, codes = extra_fields("s2beg4", first, rows, profiles["s2beg4"], result)

    def entry(src, x, field, choices):
        values = [[locate(f"x{x}y0z0")[0]+p,field[p]] for p in sorted(field)]
        return dict(src=src, writes=values, positions=[p for p,_ in values], codes=choices)

    links = {"x3y0_s2beg4": entry("x3y1_s1beg1",3,points,codes)}
    result["short"] = dict(training=rows[0]["s2beg4",first][4], validation=rows[1]["s2beg4",first][4],
                           matched=len(points))
    hand = parse(Path("/hand.bit").read_bytes(),"hand_blink")
    name = "n2beg4"
    old = profiles[name]
    target = old[0,0,"e6end4"]
    options = [[row[p] for p in sorted(row)] for row in old.values()]
    point = entry("x3y0_w6beg4",2,target,options)
    check(all(at(hand,p) == v for p,v in point["writes"]), "long exit")
    observed = [v for p,v in point["writes"]]
    check(options.count(observed) == 1 and any(observed), "long turn disambiguation")
    links["x2y0_n2beg4"] = point
    result["tail"] = dict(matched=len(target), unique=True)
    return links


def locations(locate):
    return {(x,y):locate(f"x{x}y{y}z0")[0] for x in range(1,40) for y in range(71) if tile(x,max(1,y))}


def reserved(profiles, locate):
    fields = {p for group in profiles.values() for p in next(iter(group.values()))}
    check(len(fields) == 1042, "original footprint")
    fixed = {p for pairs in read("/controls.json").values() for p,_ in pairs}
    fixed.update(p for group in read("/constants.json").values()
                 for val in group.values() for p in val["positions"])
    fixed.update(p for rows in read("/fields.json").values() for p in rows)
    for z in (0,1):
        fixed.update(locate(f"x1y56z{z}"))
    base = locate("x1y56z0")[0]
    return fields | {p-base for p in fixed}


def level(data,p):
    check(0 <= p < len(data)*8, "address")
    return data[p//8] >> (7-p%8) & 1


def history(node, bases):
    archive = read("/archive.json")
    check(archive==read("/labels.json") and len(archive)==len(set(archive))==233, "archive")
    for index, name in enumerate(archive):
        if name == "yadan_blink/area-1":
            continue
        data = Path("/samples",str(index)).read_bytes()
        check(len(data)==1259*488, "payload")
        entries = {}
        for a,b in edges(Path("/history",name).read_text()):
            if not b.endswith("."+node):
                continue
            x,y,_ = split(b.replace(".","_",1))
            if (x,y) in bases:
                u,v,source = split(a.replace(".","_",1))
                check((x,y) not in entries, "duplicate destination")
                entries[x,y] = u-x,v-y,source
        yield data,entries


def scan(result):
    from separate import window, extract
    profiles, locate = lookup()
    short(profiles, locate, result)
    bases = locations(locate)
    blocks, _, _ = window(locate,profiles)
    low = -min(bases.values())
    high = 1259*3904 - max(bases.values())
    blocks = [(max(low,a), min(a+b,high)-max(low,a)) for a,b in blocks if min(a+b,high)>max(low,a)]
    order = [p for a,b in blocks for p in reversed(range(a,a+b))]
    valid = (1 << len(order))-1
    groups = defaultdict(list)
    offsets = sorted(next(iter(profiles["w6beg4"].values())))
    stats = result["sweep"] = Counter()
    saved = list(history("w6beg4", bases))
    for data, entries in saved:
        for (x,y), group in entries.items():
            if (x,y) == (3,0):
                stats["same"] += 1
            bits = extract(data, bases[x,y], blocks)
            groups[group].append(bits)
    stats["files"] = len(saved)
    stats["records"] = sum(len(rows) for rows in groups.values())
    stats["kinds"] = len(groups)
    trial = valid
    for points in groups.values():
        for encoded in points:
            trial &= ~(encoded ^ points[0])
    fixed = reserved(profiles, locate)
    established = {base+p for base in bases.values() for p in fixed}
    target = (0,0,"n6mid4")
    possible = []
    for i, offset in enumerate(order):
        if not trial >> i & 1:
            continue
        if any(base+offset in established for base in bases.values()):
            continue
        at_target = (groups[target][0] >> i) & 1
        if all((group[0] >> i & 1) == at_target for group in groups.values()):
            continue
        possible.append((i,offset))
    stats["possible"] = len(possible)
    proposed = []
    for i,offset in possible:
        zero = level(saved[0][0],bases[39,70]+offset)
        if any(level(data,base+offset)!=zero for data,active in saved for key,base in bases.items()
               if key not in active):
            continue
        proposed.append((offset,zero,[((rows[0] >> i) & 1) for rows in groups.values()]))
    stats["eligible"] = len(proposed)
    keys = list(groups)
    stats["hot"] = sum(bits[keys.index(target)] != base for _,base,bits in proposed)
    check((stats["files"], stats["records"], stats["kinds"], stats["eligible"], stats["hot"]) ==
          (232, 82, 7, 4, 1), "long-line support")
    save("sweep",dict(order=keys, available=offsets, found=proposed))


# The turn and its alternate have independent upstream and downstream legs.
def variants():
    hand = Path("/hand.pnl").read_text()
    routes = {}
    upstream = {
        "mid": [("x3y2.f0", "x3y2.s6beg4")],
        "east": [("x3y2.f0", "x3y2.e2beg4"), ("x4y2.e2mid4", "x4y2.s2beg4"),
                 ("x4y0.s2end4", "x4y0.w1beg1")],
    }
    if sys.argv[1] in ("south","verify"):
        upstream["south"] = [("x3y2.f0","x3y2.e2beg4"), ("x5y2.e2end4","x5y2.s1beg1"),
                           ("x5y1.s1end1","x5y1.w2beg4"), ("x3y1.w2end4","x3y1.s1beg1")]
    for shape, start in upstream.items():
        for length in ("6","2"):
            via = "x3y0.w"+length+"beg4"
            incoming = dict(mid="x3y0.n6mid4", east="x3y0.w1end1", south="x3y0.s1end1")[shape]
            outgoing = "x2y0.e6end4" if length == "6" else "x2y0.w2mid4"
            route = [*start, (incoming,via), (outgoing,"x2y0.n2beg4"), ("x2y2.n2end4","x2y2.d5")]
            routes[shape+length] = route
    for length in ("2","6"):
        path = routes["mid"+length]
        outgoing = path[-2][0]
        routes["tail"+length] = [*path[:2], (outgoing,"x2y0.s2beg4"), ("x2y1.n2end4","x2y1.e2beg4"),
                                 ("x4y1.e2end4","x4y1.n1beg1"), ("x4y2.n1end1","x4y2.w2beg4"),
                                 ("x2y2.w2end4","x2y2.d5")]
    routes["restore"] = routes["mid6"]
    graph = defaultdict(list)
    touched = {dst.replace(".","_",1) for route in routes.values() for _,dst in route}
    with Path("/full.dmp").open() as f:
        for line in f:
            src, _, row = line.partition(":")
            if src.startswith(("x3y","x2y","x4y","x5y")):
                for dst in row.split():
                    if dst in touched:
                        graph[dst].append(src)

    def segment(route):
        return "\n".join(f"\t\t\t{a},{b};" for a,b in route)

    old = segment(routes["mid6"])
    check(hand.count(old)==1, "exact path")
    for name,route in routes.items():
        if sys.argv[1]!="verify" and name.startswith("tail") != (sys.argv[1]=="tail"):
            continue
        replacement = hand.replace(old,segment(route))
        use = Counter(dst for _,dst in edges(replacement))
        nodes = ["x3y2_f0"]+[dst.replace(".","_",1) for _,dst in route]
        for pred, dst, (_,pin) in zip(nodes[:-1],nodes[1:],route,strict=True):
            check(use[pin]==1 and [k for k in graph[dst] if k in nodes] == [pred], "busy or ambiguous "+pin)
        if sys.argv[1] != "south" or name.startswith("south"):
            yield name, replacement


def inputs(result):
    count = 0
    for name, text in variants():
        with Path("/out",name+".pnl").open("x") as f:
            f.write(text)
        with Path("/out",name+".adc").open("xb") as f:
            f.write(Path("/hand.adc").read_bytes())
        count += 1
    result["inputs"] = count


def normalize(text):
    body = text[text.index("Pnl Version:"):]
    body = body.replace("16'h","16'H")
    body = re.sub(r"MACRO:(\w+)",lambda m: m[0].upper(),body)
    return re.sub(r"phyID=\d+", "phyID", body)


def verify(result):
    from pins import changes
    profiles, locate = lookup()
    links = short(profiles,locate,result)
    sweep = read("/sweep.json")
    base = locate("x3y0z0")[0]
    entry = links["x2y0_n2beg4"]
    row = [base+p for p in sweep["available"]]+[base+p for p,z,v in sweep["found"]]
    image = {}
    original = parse(Path("/hand.bit").read_bytes(), "hand_blink")
    for name, raw in variants():
        root = Path("/vendor",name)
        log = (root/"td.log").read_text(errors="replace").lower()
        check(read(root/"sample.json")["steps"][0]["exit_code"] == 0 and
              "warning:" not in log and "error:" not in log,"TD status")
        check(normalize(raw) == normalize((root/"td/check.pnl").read_text()), "reloaded "+name)
        frame = parse((root/"td/design.bit").read_bytes(),"hand_blink")
        image[name] = frame
        delta = changes(frame, original)
        result[name] = dict(total=len(delta), hub=sum(at(frame,p) for p in row),
                            tail=len(set(entry["positions"]) & delta))
        if name in ("mid6","restore"):
            check(not delta,"hand reload")
    observed = {}
    for name in ("mid","east","south"):
        long, shortleg = image[name+"6"],image[name+"2"]
        diff = changes(long,shortleg)
        changeset = {p for p in diff if at(long,p) and p not in entry["positions"]}
        observed[name] = changeset
        result[name+"6"].update(all_changes=len(diff),high=len(changeset),matched=len(changeset & set(row)))
    result["distinct"] = len(set(frozenset(v) for v in observed.values()))
    check(result["distinct"]==3 and all(result[tag+"6"]["all_changes"]==8
                                        for tag in ("mid","east","south")), "joint changes")
    keys = [tuple(k) for k in sweep["order"]]
    old = profiles["w6beg4"]
    existing = sweep["available"]
    check(len(keys)==7 and len(row)==6 and len(existing)==2 and
          all(set(v)==set(existing) for v in old.values()), "scope")
    corpus = {}
    bases = locations(locate)
    for data, entries in history("w6beg4", bases):
        for site, key in entries.items():
            delta = bases[site]-base
            code = [level(data,p+delta) for p in row]
            check(corpus.setdefault(key,code) == code,"unstable complete code")
            check(code[2:] == [vs[keys.index(key)] for _,_,vs in sweep["found"]], "sweep")
    check(set(corpus)==set(keys) and old.keys() <= corpus.keys(), "coverage")
    check(all(corpus[key][:2] == [v[p] for p in existing] for key,v in old.items()), "interior")
    for name,spelling in (("mid","n6mid4"),("east","w1end1"),("south","s1end1")):
        code = [at(image[name+"6"],p) for p in row]
        check(corpus.setdefault((0,0,spelling),code)==code and sum(code)==2,"disjoint turn")
        check(not any(at(image[name+"2"],p) for p in row), "bypass")
        check(set(row) & observed[name]=={p for p,b in zip(row,code) if b},"turn position")
    target = corpus[(0,0,"n6mid4")]
    result["matches"] = sum(code==target for code in corpus.values())
    result["codes"] = len(corpus)
    check(result["matches"]==1, "ambiguous")
    links["x3y0_w6beg4"] = dict(src="x3y2_s6beg4",writes=list(zip(row,target)),positions=row,
                                   codes=list(corpus.values()))
    extra, = set.intersection(*observed.values()) - set(row)
    tail(result, entry, image, extra, locate, profiles, row)
    alternative = [base+p for p in next(iter(profiles["w2beg4"].values()))]
    residual = result["other"] = {}
    for tag in ("mid", "east", "south"):
        long, bypass = image[tag+"6"], image[tag+"2"]
        remaining = changes(long,bypass) - set(entry["positions"]) - set(row)
        check(len(remaining)==2 and not any(at(long,p) for p in remaining), "unexpected long change")
        if tag=="mid":
            check(all(at(image["tail2"],p) and not at(image["tail6"],p) for p in remaining),
                  "alternative depends on downstream")
        residual[tag] = dict(bypass_only=len(remaining), outside_known=len(remaining - set(alternative)))
    check(sum(len(v["positions"]) for v in links.values()) == 24 and
          len({p for v in links.values() for p in v["positions"]}) == 24, "joint footprint")
    faults(result, links)
    save("turns",dict(links=links))


def tail(result, entry, image, extra, locate, profiles, row):
    own = locate("x2y0z0")[0]
    rel = extra-own
    fixed = reserved(profiles, locate)
    bases = locations(locate)
    new = {p+rel for p in bases.values()}
    fixed.update(p-locate("x3y0z0")[0] for p in row)
    check(len(new)==len(bases) and
          all(not any(p+k in new for k in fixed) for p in bases.values()),"shared position")
    samples = Counter()
    codes = {}
    old = profiles["n2beg4"]
    labels = entry["positions"]+[extra]
    result["tail_proof"] = report = {}
    for data, active in history("n2beg4",bases):
        for site,key in active.items():
            samples[key] += 1
            delta = bases[site]-own
            code = [level(data,p+delta) for p in labels]
            check(codes.setdefault(key,code)==code, "tail changed")
            if key in old:
                check(code[:-1] == [old[key][p-own] for p in labels[:-1]], "old tail")
        for site, origin in bases.items():
            if site not in active:
                check(level(data,origin+rel)==0, "extra at idle")
    target = codes[0,0,"e6end4"]
    report.update(total=sum(samples.values()),sources=len(codes), selected=samples[0,0,"e6end4"],
                  unobserved=len(set(old)-set(codes)), matches=sum(code==target for code in codes.values()))
    check((report["total"],report["sources"],report["selected"],report["unobserved"]) == (384,17,15,0),
          "tail support")
    check(report["matches"]==1 and target[-1]==1,"ambiguous tail")
    for tag in ("mid","east","south"):
        for length, source in [("6","e6end4"),("2","w2mid4")]:
            check([at(image[tag+length],p) for p in labels] == codes[0,0,source], "tail intervention")
    for length in ("2","6"):
        bypass = image["tail"+length]
        check(not any(at(bypass,p) for p in labels), "disconnected tail")
        check(all(at(bypass,p) == at(image["mid"+length],p) for p in row), "displaced middle")
    entry.update(writes=list(zip(labels,target)), positions=labels, codes=list(codes.values()))


def faults(result, links):
    from fanout import flip
    from projection import frames
    from readback import reject

    def matches(image, entry):
        check(all(at(image,p)==v for p,v in entry["writes"]),"damaged route")
    # Offset of the main transfer inside the previously validated full TD file.
    raw = Path("/hand.bit").read_bytes().partition(b"\n\n")[2][148:148+624470]
    clean = frames(raw)
    damaged = 0
    for name in ("x3y0_w6beg4","x2y0_n2beg4"):
        entry = links[name]
        matches(clean,entry)
        for p in entry["positions"]:
            reject("damaged route",matches,flip(raw,p),entry)
            damaged += 1
        matches(clean,entry)
    result["faults"] = damaged


if __name__ == "__main__":
    result = {}
    try:
        {"scan":scan, "inputs":inputs, "south":inputs, "tail":inputs, "verify":verify}[sys.argv[1]](result)
    finally:
        print(json.dumps(result,indent=2))
