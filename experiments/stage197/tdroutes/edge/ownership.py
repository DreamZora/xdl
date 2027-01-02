"""Identify L-table exits independently of the divider under test."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys
import tomllib

from fanout import flip
from frames import check, parse
from readback import reject
from longline import level, locations, lookup, read, save
from pins import at, changes
from projection import frames
from trees import edges
from tiles import split, tile


REVISION = "b8f04b7f200c143107c438f57d84cf327f44d7a753a3f26c6f08b3200cfb8757"
CASES = ("base", "zero", "clock", "both", "one", "single", "restore")
PORTS = tuple(f"fx{i}" for i in range(4, 8))


def model():
    check(Path("/revision.txt").read_text().strip() == REVISION, "revision")
    table = tomllib.loads(Path("/combined.toml").read_text())
    old = {w["bit"] for s in table["sites"]+table["switches"] for w in s.get("writes", ())}
    old.update(table["modes"]["ten"]["nodes"][0]["offsets"])
    check(len(old)==4205, "scope")
    profiles, locate = lookup()
    offsets = {}
    for dst, choices in profiles.items():
        for p in next(iter(choices.values())):
            check(p not in offsets, "mixed")
            offsets[p] = dst
    check(len(offsets)==1042, "grid")
    return table, old, profiles, locate, offsets


def inventory(report):
    table, old, profiles, locate, offsets = model()
    check(Path("/revised.txt").read_text().strip()==REVISION, "unexpected kit")
    fields = read("/fields.json")
    proposal = read("/exits.json")
    extras = {p:owner for owner,((p,v),) in proposal.items() if v==1}
    check(len(extras)==len(proposal)==3 and old.isdisjoint(extras), "overlapping ownership")
    claims = {e["name"]:e for e in table["switches"] if e["name"] in proposal}
    check(proposal.keys()==claims.keys(), "unknown switches")
    report.update(revision=REVISION, previous=len(old), cases={})
    changed = (0,2,49,51,51,2,0)
    controls = read("/constants.json")
    origin = locate("x1y56z0")[0]
    sr = {base+p-origin for (x,y),base in locations(locate).items() if tile(x,y)
          for v in controls.values() for p in v["SRMUX"]["positions"]}
    check(sr.isdisjoint(extras), "overlaps reset")
    for case in CASES:
        source = Path("/"+case)
        text = (source/"check.pnl").read_text()
        raw = (source/"design.bit").read_bytes()
        td = parse(raw, "yadan_blink")
        native = frames((source/"image.bit").read_bytes())
        output = source/"revised"
        transfer = (output/"image.bit").read_bytes()
        current = frames(transfer)
        binding = read(output/"report.json")["device_bindings"]["switches"]
        switches = {(s["from"], s["index"]):s for s in binding}
        used = {switches[tuple(hop)]["name"]:switches[tuple(hop)]
                for path in read(output/"layout.json")["routes"].values() for hop in path}
        check(claims.keys()<=used.keys(), "unselected pass")
        delta = changes(td, native)
        check(len(delta)==49 and old.isdisjoint(delta) and all(at(td,p) for p in delta), "remainder")
        users = defaultdict(list)
        for net in text.split("\n\tnet ")[1:]:
            signal = net.splitlines()[0].strip()
            for a,b in edges(net):
                x,y,dst = split(b.replace(".","_",1))
                u,v,src = split(a.replace(".","_",1))
                users[x,y,dst].append((signal,(u-x,v-y,src)))
        pending = {}
        clock = set()
        for (x,y),base in locations(locate).items():
            if not tile(x,y):
                continue
            for p in delta:
                dst = offsets.get(p-base)
                if dst is not None and len(users[x,y,dst])==1:
                    (net,key), = users[x,y,dst]
                    if net != "clk_dup_1":
                        check(p not in pending, "shared candidate")
                        pending[p] = (x,y,dst,net,key)
                    else:
                        clock.update(base+k for k in next(iter(profiles[dst].values())))
        check(pending.keys()==extras.keys() and clock.isdisjoint(extras), "candidates")
        if case=="base":
            first = pending
            initial = transfer
            original = td
            prior = native
        check(first==pending and changes(td,original)==changes(native,prior) and
              len(changes(native,prior))==changed[CASES.index(case)], "different candidate")
        if case=="restore":
            check(transfer==initial, "restore")
        extra = changes(current,native)
        check(len(extra)==8 and extra <= delta and old.isdisjoint(extra) and
              changes(current,td)==delta-extra, "unrelated writes")
        failures = Counter()
        for p,(x,y,dst,net,key) in pending.items():
            edge = claims[extras[p]]
            base, rows = endpoints(edge["to"],locate,fields)
            check(edge["to"]==f"x{x}y{y}_{dst}" and edge["from"]==f"x{x}y{y}_{key[2]}" and
                  profiles[dst][key]=={p-base:1}, "physical source")
            check(all(at(td,r)==at(native,r) for r in rows), "changed truth")
            lane = int(dst[-1])
            z,i = divmod(lane,2)
            token = f"x{x}y{y}_{z}({key[2][0]}{i}.fx{i})"
            chain, = [block for block in text.split("\n\tnet ")[1:] if block.splitlines()[0].strip()==net]
            check(sum(token in block for block in re.findall(r"feedthroughs\s*\{([^}]*)\}",chain))==1,
                  "missing declaration")
            intended = truth(rows,key[2][0]) | {p:1}
            actual = used[edge["name"]]
            check(len(actual["writes"])==17 and {v["bit"]:v["value"] for v in actual["writes"]}==intended
                  and actual["claims"]==edge["claims"], "changed claims")
            identify(td, p, rows, key[2][0])
            identify(current,p,rows,key[2][0])
            # The ninth package preserves the table but misses the exit.
            failures[reject("pass disabled",identify,native,p,rows,key[2][0])] += 1
            if case=="base":
                for chosen, reason in ((p,"pass disabled"),(rows[0],"pass truth")):
                    fault = flip(transfer,chosen)
                    check(changes(current,fault)=={chosen}, "wrong fault")
                    failures[reject(reason,identify,fault,p,rows,key[2][0])] += 1
                for other in "abcd":
                    if other != key[2][0]:
                        failures[reject("pass truth",identify,current,p,rows,other)] += 1
                identify(current,p,rows,key[2][0])
        report["cases"][case] = dict(candidates=len(pending), changed=len(changes(td,original)),
                                     adopted_bits=17*len(pending), other_fixes=len(extra-pending.keys()),
                                     unaccounted=len(delta-extra), rejected=failures)


def identify(image, position, rows, pin):
    check(at(image,position)==1, "pass disabled")
    observed = {p:at(image,p) for p in rows}
    check([choice for choice in "abcd" if truth(rows,choice)==observed]==[pin], "pass truth")


def truth(positions, pin):
    axis = "abcd".index(pin)
    return {p:(row >> axis)&1 for row,p in enumerate(positions)}


def endpoints(label, locate, fields):
    x,y,dst = split(label)
    check(tile(x,y) and dst in PORTS, "not an L exit")
    lane = int(dst[-1])
    z,i = divmod(lane,2)
    base = locate(f"x{x}y{y}z0")[0]
    shift = base-locate("x1y56z0")[0]
    rows = [p+shift for p in fields[f"z{z}_G{i}"]]
    check(len(set(rows))==len(rows)==16, "row identity")
    return base, rows


def offsite(profiles, locate, report):
    # Only ordinary columns. A used FX port can also be a direct slice output.
    offsets = {}
    for dst in PORTS:
        lane = int(dst[-1])
        z,i = divmod(lane,2)
        low = (0,0,f"slice[{z}].fx[{i}]")
        (p,) = next(iter(profiles[dst].values()))
        expected = {(0,0,f"{pin}{lane}"):{p:1} for pin in "abcd"}
        check(profiles[dst]==(expected | {low:{p:0}}), "changed exit observations")
        offsets[dst] = p
    bases = {key:base for key,base in locations(locate).items() if key[1]!=0}
    fields = read("/fields.json")
    archive = read("/archive.json")
    check(archive==read("/labels.json") and len(archive)==len(set(archive))==233, "archive")
    counts = {dst: Counter() for dst in PORTS}
    collisions = defaultdict(Counter)
    for index,name in enumerate(archive):
        if name == "yadan_blink/area-1":
            continue
        data = Path("/samples",str(index)).read_bytes()
        check(len(data)==1259*488, "payload")
        text = Path("/history",name).read_text()
        entries = {}
        for net in text.split("\n\tnet ")[1:]:
            for a,b in edges(net):
                if ".fx" not in b:
                    continue
                x,y,dst = split(b.replace(".","_",1))
                if (x,y) not in bases or dst not in PORTS:
                    continue
                u,v,src = split(a.replace(".","_",1))
                check((x,y,dst) not in entries, "duplicate destination")
                key = u-x,v-y,src
                check(key in profiles[dst], "unknown source")
                pin = src[0]
                expected = profiles[dst][key][offsets[dst]]
                entries[x,y,dst] = expected
                if expected:
                    n = int(dst[-1])
                    z,i = divmod(n,2)
                    token = f"x{x}y{y}_{z}({pin}{i}.fx{i})"
                    check(sum(token in block for block in re.findall(r"feedthroughs\s*\{([^}]*)\}",net))==1,
                          "undeclared pass")
                    _, rows = endpoints(f"x{x}y{y}_{dst}",locate,fields)
                    check(all(level(data,p)==v for p,v in truth(rows,pin).items()), "non-identity pass")
                    collisions[x,y,dst][pin] += 1
                    counts[dst]["passes"] += 1
                else:
                    counts[dst]["logic"] += 1
        for (x,y),base in bases.items():
            for dst,p in offsets.items():
                check(level(data,base+p)==entries.get((x,y,dst),0), "exit mismatch")
    for dst, data in counts.items():
        data["unused"] = len(bases)*232-data["passes"]-data["logic"]
    report["samples"] = counts
    return collisions


def proposal(report):
    table, old, profiles, locate, _ = model()
    fields = read("/fields.json")
    collisions = offsite(profiles, locate, report)
    borrowed = [edge for edge in table["switches"] if edge.get("claims",{}).get("pass_"+edge["to"])]
    check(len(borrowed)==13, "original borrow count")
    extra = {}
    controls = read("/constants.json")
    origin = locate("x1y56z0")[0]
    stats = []
    for edge in borrowed:
        x,y,dst = split(edge["to"])
        if dst not in PORTS:
            continue
        u,v,src = split(edge["from"])
        check((x,y)==(u,v) and src[0] in "abcd" and src[1:]==dst[2:], "pass pin")
        check(edge["claims"]=={"pass_"+edge["to"]:1} and
              table["pools"]["pass_"+edge["to"]]==1, "pool")
        base, rows = endpoints(edge["to"], locate, fields)
        expected = truth(rows,src[0])
        check({w["bit"]:int(w["value"]) for w in edge["writes"]}==expected, "truth rows")
        ((p,value),) = profiles[dst][0,0,src].items()
        check(base+p not in old and value==1, "existing owner")
        check(not any(p+origin in record["SRMUX"]["positions"] for record in controls.values()), "reset bit")
        visits = collisions[x,y,dst]
        check(visits[src[0]]>0, "unseen at target site")
        extra[edge["name"]] = [[base+p,value]]
        stats.append(dict(same_site=sum(visits.values()), same_pin=visits[src[0]], different_pins=len(visits)))
    check(len(extra)==len({p for ((p,_),) in extra.values()})==3, "scope")
    report["support"] = stats
    save("exits",extra)


if __name__=="__main__":
    result = {}
    try:
        {"inventory":inventory, "proposal":proposal}[sys.argv[1]](result)
    finally:
        print(json.dumps(result,indent=2))
