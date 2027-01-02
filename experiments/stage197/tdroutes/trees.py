"""Check routed clock endpoints separately from ordinary wires named clk."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
from xml.etree import ElementTree

from frames import check, parse
from readback import payload, reject
import pins


def edges(net):
    return re.findall(r"^\s+(x[^,;\s]+),(x[^;\s]+);$", net, re.M)


def endpoints(text, board):
    instances = {}
    for body in text.split("\n\tinstance ")[1:]:
        name = body.splitlines()[0].strip()
        cell = body.split("\n\t}")[0]
        location = re.search(r"location x(\d+)y(\d+)_(\d+);",cell)
        if not location:
            continue
        attrs = dict(re.findall(r"^\s+(\w+)[:=](.+)$",cell,re.M))
        instances[name] = (*location.groups(),attrs)
    nets = {b.splitlines()[0].strip():b for b in text.split("\n\tnet ")[1:]}
    actual = nets["clk_dup_1"]
    pins = actual
    if not board:
        check("spine, clki," in actual and "spine, clko," in nets["global_clk"] and
              not edges(nets["global_clk"]), "merged network")
        pins += "\n"+nets["global_clk"]
    result = {}
    check("input clk x14y0_2 pb14c;" in text and "clk_syn_2, di, [14,0]" in actual and
          instances["clk_syn_2"][3]["LOCATION"] == "P34", "source pad")
    for name,pin,x,y in re.findall(r"^\s*([^,\s]+), (clk|osclk), \[(\d+),(\d+)\] ;$",pins,re.M):
        a,b,z,params = instances[name]
        check((a,b)==(x,y), "wrong site")
        if pin=="clk":
            key = f"x{x}y{y}.slice[{z}].clk"
            value = params["CLKMUX"]
        else:
            key = f"x{x}y{y}.pad[{z}].osclk"
            location = "P52" if "design  yadan_monitor\n" in text else "P23"
            check(params["LOCATION"]==location and params["DO_DFFMODE"]=="FF", "output clock")
            value = params["OUTSCLKMUX"]
        check(value in ("CLK","INV") and key not in result, "endpoint")
        result[key] = value
    return edges(actual), result, nets


def connect(rows, terminals):
    incoming = {}
    for a,b in rows:
        check(b not in incoming, "two sources")
        incoming[b] = a
    root = "x14y0.inck_2"
    check(root not in incoming, "root")
    for terminal in terminals:
        check(terminal in incoming, "missing sink")
    paths = {}
    union = set()
    for terminal in terminals:
        node = terminal
        seen = set()
        path = []
        while node != root:
            check(node not in seen, "cycle")
            check(node in incoming, "missing segment")
            path.append(node)
            seen.add(node)
            node = incoming[node]
        paths[terminal] = tuple(reversed(path))
        union.update(seen)
    check(union == incoming.keys(), "dangling segment")
    return paths


def track(path):
    records = [re.fullmatch(r"x\d+y\d+\.(?:hpspx|hspx|vpbx|gclk|iogclk|iovpbx)(\d+)[lrtb]?", s)
               for s in path]
    numbers = [m[1] for m in records if m]
    check(len(numbers)>=4 and len(set(numbers))==1, "wrong track")
    return numbers[0]


def polarity(image, address, base, setting):
    check(pins.at(image,address)^base == int(setting=="INV"), "clock polarity")


def scan(text, image, fields, locate, profiles, board, report, actual):
    import tiles
    rows, terminals, nets = endpoints(text,board)
    paths = connect(rows, terminals)
    check(paths == connect(reversed(rows),terminals), "ordering")
    stats = report["boards" if board else "buffered"]
    stats["designs"] += 1
    stats["wires"] += len(rows)
    stats["hubs"] += sum(".hpspx" in b for _,b in rows)
    stats["multiple_hubs"] += int(sum(".hpspx" in b for _,b in rows)>1)
    actual.update(rows)
    controls = report["controls"]
    for terminal, path in paths.items():
        i = track(path)
        stats["track_"+i] += 1
        if "pad[" in terminal:
            stats["pad"] += 1
            continue
        tile,z = re.fullmatch(r"(x\d+y\d+)\.slice\[(\d)\].clk",terminal).groups()
        check(path[-2] == tile+".clk_s"+z and path[-3] == tile+".clk"+str(int(z)//2)
              and path[-4] == tile+".gclk"+i, "branch")
        stats["slices"] += 1
        bit,base = fields[z][0]
        address = bit+locate(tile+"z0")[0]-locate("x1y56z0")[0]
        polarity(image,address,base,terminals[terminal])
        stats[terminals[terminal]] += 1
        if board and "cycle" not in controls:
            before = next(a for a,b in rows if b == path[-2])
            broken = [(a,b) for a,b in rows if b != path[-2]]
            controls.extend([reject("missing segment",connect,broken,terminals),
                             reject("two sources",connect,rows+[("extra",path[-2])],terminals),
                             reject("cycle",connect,broken+[(terminal,path[-2])],terminals),
                             reject("wrong track",track,(*path[:-4],tile+".gclk99",*path[-3:])),
                             reject("clock polarity",polarity,image,address,base^1,terminals[terminal])])
            check(paths == connect(broken+[(before,path[-2])], terminals),"restore")
            polarity(image,address,base,terminals[terminal])
    if board:
        check(any(".pad[" in p for p in paths),"pad route")
        if "missing sink" not in controls:
            pad = next(p for p in paths if ".pad[" in p)
            other = dict(terminals)
            other["wrong.osclk"] = other.pop(pad)
            controls.append(reject("missing sink",connect,rows,other))
        for name,net in nets.items():
            links = edges(net)
            for a,b in links:
                x,y,d = tiles.split(b.replace(".","_",1))
                if not tiles.tile(x,y) or not d.startswith(("clk","vpbx","gclk")):
                    continue
                if name=="clk_dup_1":
                    domain = "distributed"
                else:
                    check(d in ("clk0","clk1") and any(src==b for src,_ in links)
                          and not any(dst.endswith(".clk") for _,dst in links),"not a relay")
                    domain = "relay"
                stats[domain] += 1
                p,q,source = tiles.split(a.replace(".","_",1))
                known = profiles.get(d,{}).get((p-x,q-y,source))
                if known is not None:
                    base = locate(f"x{x}y{y}z0")[0]
                    check(all(pins.at(image,base+delta)==value for delta,value in known.items()),
                          "prior selector")
                    stats[domain+"_observed"] += 1
                    stats[domain+"_bits"] += len(known)
                else:
                    stats[domain+"_gap"] += 1
    return len(paths)


def main():
    from gaps import install
    profiles, locate = install()
    fields = json.loads(Path("/controls.json").read_bytes())
    report = dict(boards=Counter(),buffered=Counter(),controls=[],graph=Counter())
    actual = Counter()
    for group in json.loads(Path("/cases.json").read_text()).values():
        for design in group:
            record = json.loads((Path("/stats")/design).read_bytes())
            check(record["sta"]["period_ns"]==41.666,"clock period")
            raw = (Path("/images")/design).read_bytes()
            image = parse(raw, design.split("/")[0])
            text = (Path("/plans")/design).read_text()
            n = scan(text,image,fields,locate,profiles,True,report,actual)
            clock, = ElementTree.parse(Path("/clocks")/design).findall("groups/clock_group")
            check(clock.get("name")=="clk" and int(clock.get("endpoints"))==n==int(clock.get("clocks"))
                  and clock.get("nonclocks")=="0", "endpoint count")
    for tile in ("x3y54","x38y4"):
        for z in range(4):
            for mask in (0,63,41,22,64):
                td = Path("/buffered")/(tile+"z"+str(z))/str(mask)/"td"
                image = payload((td/"design.bit").read_bytes())
                n = scan((td/"design.pnl").read_text(),image,fields,locate,profiles,False,report,actual)
                check(n == 1, "buffered endpoint")
    counts = report["graph"]
    needed = {a.replace(".","_",1) for a,_ in actual}
    outgoing = {}
    with Path("/full.dmp").open() as lines:
        for row in lines:
            src,_,succ = row.partition(":")
            if src in needed:
                outgoing[src] = succ.split()
    for (a,b),copies in actual.items():
        src,dst = a.replace(".","_",1), b.replace(".","_",1)
        multiplicity = outgoing.get(src,[]).count(dst)
        tag = "absent" if not multiplicity else "unique" if multiplicity==1 else "parallel"
        counts[tag] += copies
        counts[tag+"_distinct"] += 1
    print(json.dumps(report,indent=2))
    stats = report["boards"]
    check(stats["distributed_gap"]+stats["relay_gap"]==9193,"legacy denominator")
    check(stats["distributed_observed"]+stats["relay_observed"]==1471,"covered count")
    check(stats["distributed"]+stats["relay"]==10664 and stats["designs"]==156,"complete inventory")


if __name__ == "__main__":
    main()
