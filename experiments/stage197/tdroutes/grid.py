"""Infer checked hops from independent controls and emit a single bounded physical graph."""
from collections import Counter, defaultdict, deque
import json
from pathlib import Path
import re
import sys

import audit_chain as pair
import chain
from frames import check
import pins
import projection
from readback import reject


TILES = {f"x{x}y{y}":(x,y) for x in (*range(2,8),9,10) for y in range(51,56)}
ROUTING = dict(TILES)
ALIGNMENT = Path("/alignment.json")
if ALIGNMENT.exists():
    ROUTING.update({f"x8y{y}":(8,y) for y in range(51,56)})
CASES = json.loads(Path("/cases.json").read_text())
TARGET = re.compile(r"(?:[nesw][12]beg[0-9]+|[ab]2)")


def point(text):
    x,y = re.fullmatch(r"x(\d+)y(\d+)",text).groups()
    return int(x),int(y)


def lookup(profiles):
    # Only resolve explicit observed exits. An alias can only represent
    # a conductor in its own net and on a unique incoming physical edge.
    names = {name for name in profiles if TARGET.fullmatch(name)}
    targets = {tile+"_"+name for tile in ROUTING for name in names}
    samples = []
    plans = sorted(Path("/training-plans").glob("*/*"))
    check(len(plans) == 54, "training layouts")
    for plan in plans:
        for net in plan.read_text().split("\n\tnet ")[1:]:
            pairs = [(a.replace(".","_",1),b.replace(".","_",1))
                     for a,b in re.findall(r"^\s+(x[^,\s]+),(x[^;\s]+);$", net, re.M)]
            seen = {b for _,b in pairs}
            for src,dst in pairs:
                tile,name = dst.split("_",1)
                if name in names:
                    x,y = point(tile)
                    if 2 <= x <= 38 and 2 <= y <= 69 and x%8:
                        samples.append((src,dst,seen))
                        targets.add(dst)
    incoming = defaultdict(list)
    nodes = set()
    with Path("/full.dmp").open() as fp:
        for row in fp:
            src, _, values = row.partition(":")
            if src.startswith("x"):
                nodes.add(src)
                for dest in values.split():
                    if dest in targets:
                        incoming[dest].append(src)
    observations = defaultdict(set)
    for src,dst,seen in samples:
        candidates = [n for n in incoming[dst] if n in seen and (src not in nodes or n == src)]
        if len(candidates) != 1:
            continue
        at, name = candidates[0].split("_",1)
        tile, label = src.split("_",1)
        if name != "f0" and not TARGET.fullmatch(name):
            continue
        x,y = point(dst.split("_",1)[0])
        a,b = point(tile)
        p,q = point(at)
        if 1 <= p <= 39 and 1 <= q <= 70 and p%8:
            observations[a-x,b-y,label].add((p-x,q-y,name))
    return incoming, observations


def inventory(locate, profiles):
    incoming, aliases = lookup(profiles)
    counts = Counter()
    edges = {}
    for tile,(x,y) in ROUTING.items():
        special = tile not in TILES
        base = locate(tile+"z0")[0]
        if special:
            base += json.loads(ALIGNMENT.read_bytes())["shift"]
        for dest,choices in sorted(profiles.items()):
            if not TARGET.fullmatch(dest) or (special and "beg" not in dest):
                continue
            node = tile+"_"+dest
            for (dx,dy,label),writes in sorted(choices.items()):
                candidates = aliases.get((dx,dy,label),set())
                sources = []
                for a,b,name in sorted(candidates):
                    origin = f"x{x+a}y{y+b}"
                    key = origin+"_"+name
                    if origin in ROUTING and (origin in TILES or "beg" in name):
                        sources.extend([key]*incoming[node].count(key))
                if not sources:
                    continue
                if len(sources) != 1:
                    counts["multiple"] += 1
                    continue
                if sum(v == writes for v in choices.values()) > 1 or not any(writes.values()):
                    counts["unresolved"] += 1
                    continue
                src, = sources
                check(src != node, "self connection")
                values = {base+d:v for d,v in writes.items()}
                local = f"x{x+dx}y{y+dy}."+label
                entry = edges.setdefault((src,node),(local,values))
                check(entry == (local,values), "inconsistent physical edge")
    if ALIGNMENT.exists():
        added = [(a,b) for a,b in edges if a.startswith("x8y") or b.startswith("x8y")]
        check(len(edges)-len(added)==7791, "old graph lost edges")
        counts["special_edges"] = len(added)
    return edges, counts


def endpoint(name):
    start, end = CASES[name]
    return start+"_f0", end+("_b2" if start == end else "_a2")


def reach(edges, root, goal):
    outgoing = defaultdict(list)
    for a,b in edges:
        outgoing[a].append(b)
    queue = deque([(root,0)])
    seen = {root}
    while queue:
        node,n = queue.popleft()
        if node == goal:
            return n
        for target in outgoing[node]:
            if target not in seen:
                queue.append((target,n+1))
                seen.add(target)
    return None


def emit(locate, edges, counts):
    top = Path("/out")
    recipe = Path("/window.toml").read_text().split("[recipe]")[1].split("[modes.read]")[0]
    terms = ["[recipe]"+recipe, '[modes.read]\nrole="input"\noutput="drive"',
             '[modes.send]\nrole="output"\ninput="sense"']
    all_wires = {wire for edge in edges for wire in edge}
    resources = []
    owners = {}
    for tile,(x,y) in TILES.items():
        for z in (0,1):
            site = tile+f"z{z}"
            addresses = locate(site)
            for p in addresses:
                check(p not in owners, "aliased truth")
                owners[p] = site
            resources.append(site)
            terms.append(f'[modes.{site}]\nrole="logic"\ninputs=["a","b","c","d"]\noutput="q"\n'
                         'result="out"\nnodes=[{name="out",op="table",address=["a","b","c","d"],offsets='
                         +json.dumps(addresses)+'}]')
            names = {p:tile+"_"+p+str(2*z) for p in "abcd"}
            names["q"] = tile+"_f"+str(2*z)
            all_wires.update(names.values())
            ports = ",".join(f'{p}="{w}"' for p,w in names.items())
            terms.append(f'[[sites]]\nname="{site}"\nx={x}\ny={y}\nmode="{site}"\n'
                         f'resources=["{site}"]\nbase=0\npins={{{ports}}}')
        for role in ("input","output"):
            for terminal in ("a0","b0","c0","d0","a2","b2","c2","d2") if role=="input" else ("f2",):
                name = tile+"_"+terminal
                mode,pin = ("read","drive") if role == "input" else ("send","sense")
                resources.append(name)
                terms.append(f'[[sites]]\nname="tap_{name}"\nx={x}\ny={y}\npad="{name}"\n'
                             f'mode="{mode}"\nresources=["{name}"]\npins={{{pin}="{name}"}}')
    for index, ((a,b),(_,writes)) in enumerate(sorted(edges.items())):
        for p in writes:
            check(owners.setdefault(p,b) == b, "shared bit")
        values = ",".join(f"{{bit={p},value={json.dumps(bool(v))}}}" for p,v in sorted(writes.items()))
        terms.append(f'[[switches]]\nname="hop{index}"\nfrom="{a}"\nto="{b}"\nwrites=[{values}]')
    header = ('schema=2\npart="grid"\npackage="observation"\nrevision="network-1"\n'
              'requires=["logic","routing","frames"]\nbits=4915136\n'
              f'wires={json.dumps(sorted(all_wires))}\nresources={json.dumps(resources)}\n')
    (top/"data").mkdir()
    with (top/"data/device.toml").open("x") as f:
        f.write(header+"\n"+"\n\n".join(terms)+"\n")
    (top/"bindings").mkdir()
    distances = {}
    for name,(start,end) in CASES.items():
        binding = {p:start+"_"+p+"0" for p in "abcd"}
        binding.update(e=end+("_a2" if start==end else "_b2"), f=end+"_c2", g=end+"_d2", y=end+"_f2")
        with (top/"bindings"/(name+".json")).open("x") as f:
            json.dump(dict(part="grid",package="observation",pins=binding),f)
        distances[name] = reach(edges,*endpoint(name))
    return dict(tiles=len(TILES), routing_tiles=len(ROUTING), tables=2*len(TILES), sites=len(resources), wires=len(all_wires),
                edges=len(edges), excluded=counts, shortest=distances)


def trace(data, name, incoming):
    root, goal = endpoint(name)
    dst = goal
    path, reached = [], set()
    while dst != root:
        check(dst not in reached, "cycle")
        reached.add(dst)
        valid = [(src,values) for src,values in incoming[dst]
                 if all(pins.at(data,p) == v for p,v in values.items())]
        check(len(valid)==1, "no unique predecessor")
        src, fields = valid[0]
        path.append((src,dst,fields))
        dst = src
    return path[::-1]


def physical(folder, start, end, path, first, second):
    report = json.loads((folder/"report.json").read_bytes())
    layout = json.loads((folder/"layout.json").read_bytes())
    cells = json.loads((folder/"circuit.json").read_bytes())["cells"]
    bindings = report["device_bindings"]
    check(report["unknown_switch_delays"] == report["switches"] == len(path)
          and report["timing"] == "not_verified" and report["board"] == "not_run", "status")
    locations = {bindings["sites"][s]["name"]: cell for s,cell in zip(layout["sites"],cells,strict=True)}
    check(len(locations) == len(cells) == 10, "two LUTs")
    left, right = locations[start+"z0"], locations[end+"z1"]
    nets = {cell["name"]:cell["outputs"]["O"] for cell in cells if cell["kind"]=="input"}
    nets["h"] = left["outputs"]["O"]
    check(right["outputs"]["O"] == locations["tap_"+end+"_f2"]["inputs"]["I"], "output")
    for cell, pins_in, value in zip((left,right),("abcd","ehfg" if start == end else "hefg"),
                                    pair.logic(first,second,start==end), strict=True):
        check(cell["inputs"] == {f"I{i}":nets[p] for i,p in enumerate(pins_in)}, "placed pin")
        check(cell["params"] == [value>>i&1 for i in range(16)], "placed truth")
    check(sum(map(len,layout["routes"].values())) == len(path), "external routes")
    nodes = bindings["wires"]
    switches = {(s["from"], s["index"]):s["to"] for s in bindings["switches"]}
    actual = {(nodes[w],nodes[switches[w,k]]) for w,k in layout["routes"][str(nets["h"])]}
    check(actual == {(a,b) for a,b,_ in path}, "physical connection")


def transmission(root, requested):
    check(json.loads((root/"sample.json").read_text())["steps"][0]["exit_code"] == 0, "reload failure")
    log = (root/"td.log").read_text(errors="replace")
    check(not re.search("error:|warning:",log,re.I) and
          'start command "read_pnl ./original.pnl"' in log and
          'start command "read_adc ./original.adc"' in log and
          'start command "route' not in log, "changed reload mode")
    count, = re.findall(r"Init pips completely, net num: 10, pip num: (\d+)", log)
    check(int(count)+26 == len(re.findall(r"^\s*x[^,\s]+,[^;\s]+;$",requested,re.M)), "reload count")

    def normalize(text):
        result = re.sub(r"phyID=\d+", "phyID", text[text.index("Pnl Version:"):])
        for name in ("producer","consumer"):
            result = result.replace("MACRO:"+name.upper(), "MACRO:"+name)
        return result.replace("16'B","16'b")
    check(normalize((root/"td/check.pnl").read_text()) == normalize(requested), "changed PNL")
    return pins.payload((root/"td/design.bit").read_bytes())


def compare_route(name, case, path, edges, row):
    root = Path("/controls-td")/name/case
    start, end = CASES[name]
    words = pair.logic(*chain.EDITS[case], start==end)
    image, identity, details = pair.vendor(root, (start,end), words)
    nets = identity[1]
    interconnect = nets["h"]
    planned = [(edges[a,b][0],b.replace("_",".",1)) for a,b,_ in path]
    row.update(ordinary_steps=len(interconnect)-2, ordinary_same=planned==interconnect[1:-1],
               external_bridges=details["outside_bridges"])
    if row["ordinary_same"]:
        return image, identity
    # No guessed mapping of a borrowed LUT or two physical drivers.
    text = (root/"td/design.pnl").read_text()
    block = text.split("\n\tnet h\n")[1].split("\n\t}")[0]
    check("feedthroughs" not in block, "internal LUT bridge")
    used = {d for key, path in nets.items() if key != "h" for _, d in path}
    conflict = {d for _,d in planned} & used
    row["external_conflicts"] = len(conflict)
    if conflict:
        return None, identity
    marker = "\n\t\troute\n\t\t{\n"
    begin = text.index(marker, text.index("\n\tnet h\n"))+len(marker)
    stop = text.index("\n\t\t}", begin)
    requested = [interconnect[0], *planned, interconnect[-1]]
    fragment = "\n".join(f"\t\t\t{a},{b};" for a,b in requested)
    updated = text[:begin] + fragment + text[stop:]
    key = name+"-"+case
    if Path("/reencoded").exists():
        return transmission(Path("/reencoded")/key,updated), identity
    dest = Path("/out/sources")
    dest.mkdir(exist_ok=True)
    for ext, value in [(".pnl",updated),(".adc",(root/"truth.adc").read_text())]:
        with (dest/(key+ext)).open("x") as f:
            f.write(value)
    return None, identity


def review(locate, edges):
    incoming = defaultdict(list)
    for (src,dst),(_,values) in edges.items():
        incoming[dst].append((src,values))
    report = {}
    for name, (start,end) in CASES.items():
        tables = dict(first=locate(start+"z0"),second=locate(end+"z1"))
        shortest = reach(edges,*endpoint(name))
        rows = report[name] = {}
        for case,(first,second) in chain.EDITS.items():
            folder = Path("/runs")/name/case/"delivery"
            raw = (folder/"image.bit").read_bytes()
            data = projection.frames(raw)
            path = trace(data,name,incoming)
            pair.recover(data,tables,[path],start == end,first,second)
            fields = set(tables["first"]+tables["second"]) | {p for _,_,v in path for p in v}
            pair.observed(data,fields)
            physical(folder,start,end,path,first,second)
            if case == "base":
                baseline = raw,data,path
                reject("unrelated write",pair.observed,pair.flip(data,0),fields)
                a,b,values = path[-1]
                modified = defaultdict(list,incoming)
                modified[b] = [*incoming[b], ("extra",values)]
                reject("no unique predecessor",trace,data,name,modified)
                missing = defaultdict(list,incoming)
                missing[b] = [v for v in incoming[b] if v[0]!=a]
                reject("no unique predecessor",trace,data,name,missing)
                check(trace(data,name,incoming)==path, "driver recovery")
            check(path==baseline[2], "edited route changed")
            delta = pins.changes(data,baseline[1])
            expected = dict(first={tables["first"][10]}, second={tables["second"][0],tables["second"][15]})
            check(delta == expected.get(case,set()), "unexpected change")
            if case=="restore":
                check(raw == baseline[0], "restore")
            rows[case] = dict(steps=len(path), shortest=shortest, vectors=128, fields=len(fields),
                              changed=len(delta))
            if ALIGNMENT.exists():
                rows[case]["special_hops"] = sum(b.startswith("x8y") for _, b, _ in path)
                if name == "across":
                    for _, b, _ in path:
                        if b.startswith("x8y"):
                            broken = defaultdict(list, incoming)
                            broken[b] = []
                            reject("no unique predecessor",trace,data,name,broken)
                            check(trace(data,name,incoming)==path,"column restore")
            if Path("/controls-td").exists():
                row = rows[case]
                image, identity = compare_route(name, case, path, edges, row)
                if case == "base":
                    vendor_base = image, identity
                check(identity == vendor_base[1], "ordinary wiring changed")
                if image is not None:
                    check(vendor_base[0] is not None, "different external conflict")
                    row["wrong"] = len(pins.changes(data,image) & fields)
                    row["delta_errors"] = len(pins.changes(vendor_base[0],image) ^ delta)
                    if not row["wrong"]:
                        check(trace(image,name,incoming)==path,"vendor reconstruction")
                    row["matched"] = not row["wrong"] and not row["delta_errors"]
    return report


def main():
    locate, profiles, _ = pair.derive()
    edges, counts = inventory(locate, profiles)
    if sys.argv[1] == "prepare":
        report = emit(locate,edges,counts)
    else:
        report = review(locate,edges)
    print(json.dumps(report, indent=2))
    if sys.argv[1] == "compare" and not all(
            v.get("matched") for group in report.values() for v in group.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
