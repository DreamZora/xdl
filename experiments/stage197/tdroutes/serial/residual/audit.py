"""Read every main record, reconstruct actual assignments and check unknown positions separately."""
from collections import defaultdict,Counter
from copy import deepcopy
import json
from pathlib import Path
import re
import sys
import tomllib

from frames import check, parse, WIDTH, FRAMES
from pins import at, changes
from projection import frames
from readback import reject
from trees import edges


def read(name):
    return json.loads(Path("/"+name+".json").read_bytes())


def load(name):
    return tomllib.loads(Path("/"+name+".toml").read_text())


def fixed(owner):
    pairs = owner.get("writes",[])
    result = {w["bit"]:w["value"] for w in pairs}
    check(len(result)==len(pairs),"duplicate setting")
    return result


def declarations(rows,report):
    first, prior, final = map(load, ("overlap","routes","model"))
    check((first|{"switches":[]})==(prior|{"switches":[]}),"E5 graph")
    removed = {}
    for a,b in zip(first["switches"],prior["switches"],strict=True):
        if a==b:
            continue
        old,new = fixed(a),fixed(b)
        check(a["to"].endswith("_e5") and (a|{"writes":[]})==(b|{"writes":[]}) and
              (len(old),len(new))==(17,11) and new.items() <= old.items(),"E5 owner")
        removed.update({p:v for p,v in old.items() if p not in new})
    check(len(removed)==18 and not any(removed.values()),"E5 retraction")
    check(prior|{"sites":[]} == final|{"sites":[]} and not final.get("ones"),"previous route")
    prior_edges = {s["to"]:s for s in prior["switches"]}
    check(len(prior_edges)==len(prior["switches"])==1065,"route inventory")
    fixed_arcs = sum(not fixed(s) for s in prior_edges.values())
    original = {}
    for s in prior["sites"]+prior["switches"]:
        check(original.keys().isdisjoint(fixed(s)),"previous collision")
        original.update(fixed(s))
    check(len(original)==9768 and not original.keys() & removed.keys(),"previous scope")
    expected = defaultdict(dict)
    claimed = {}
    state = read("registers")["sites"]
    roots = {r["root"] for r in rows}
    check(state.keys()=={r["root"] for r in rows if r["group"]=="register"},"state coverage")
    shared = Counter()
    for wire,entries in sorted(state.items()):
        tile,lane = re.fullmatch(r"(x\d+y\d+)_q([0-7])",wire).groups()
        loc = tile,int(lane)//2
        for p,v in entries:
            check(p not in original,"state overlaps route")
            shared[p] += 1
            if p in claimed:
                check(claimed[p]==(loc,v) and p not in expected[wire],"invalid shared setting")
            else:
                claimed[p] = loc,v
                expected[wire][p]=v
    check(Counter(shared.values())=={1:286,2:156},"state requests")
    functions = read("functions")
    check(functions["target"]=="yadan_monitor/timing-23","function identity")
    logic = {}
    for name,item in functions["functions"].items():
        tile,z,i = re.fullmatch(r"(x\d+y\d+)z([0-3])q([01])",name).groups()
        n = str(2*int(z)+int(i))
        output = tile+("_fx" if item["kind"]=="M_FX" else "_f")+n
        check(output==item["output"] and (output in roots)==item["routed"], "output plan")
        owner = output if item["routed"] else tile+"_q"+n
        check(owner in roots,"unbound logic")
        for p,v in item["writes"]:
            check(p not in original and p not in claimed and p not in logic, "logic overlap")
            logic[p] = v
            expected[owner][p] = v
    check(len(logic)==2497,"logic width")
    for a,b in zip(prior["sites"],final["sites"],strict=True):
        check(a|{"writes":[]}==b|{"writes":[]},"station identity")
        extra = expected.get(b["pins"]["p"],{})
        check(fixed(a)|extra==fixed(b),"missing or misplaced write")
    report["ownership"] = dict(initial=len(original)+len(removed), withdrawn=len(removed),
          routing_and_pads=len(original), logic=len(logic), register_requests=sum(shared.values()),
          shared_registers=sum(v>1 for v in shared.values()), register_bits=len(claimed),
          previous_without_writes=fixed_arcs, reclaimed_by_logic=len(removed.keys() & logic.keys()))
    return final


def placement(rows):
    plan = {}
    for net in Path("/subject.pnl").read_text().split("\n\tnet ")[1:]:
        for a,b in edges(net):
            if ".slice[" in b or ".pad[" in b:
                dest = b.replace(".","_",1)
                check(dest not in plan,"duplicate physical input")
                plan[dest] = a.replace(".","_",1),net.splitlines()[0].strip()
    check(len(rows)==len(plan)==460 and len({r["root"] for r in rows})==108,"endpoints")
    for row in rows:
        check(plan[row["id"]]==(row["sink"],row["net"]),"wrong terminal")


def emitted(model, case, rows, prefix=""):
    folder=prefix+case
    result = read(folder+"/report")
    check(result["implementation"]=="native" and result["status"]=="ok"
          and result["timing"]=="not_verified" and result["board"]=="not_run","native scope")
    table = result["device_bindings"]
    for attr in ("revision","resources","wires","pools"):
        check(table[attr]==model[attr], "graph identity")
    wires = table["wires"]
    arcs = {}
    for s,t in zip(model["switches"],table["switches"],strict=True):
        check((s["from"],s["to"],s["name"],fixed(s))==(wires[t["from"]],wires[t["to"]],t["name"],fixed(t))
              and not t["invert"] and s.get("claims",{})==t["claims"],"compiled switch")
        arcs[t["from"],t["index"]] = s
    check(len(arcs)==len(model["switches"]),"edge identity")
    layout = read(folder+"/layout")
    circuit = read(folder+"/circuit")["cells"]
    drivers = {}
    terminals = {}
    written = {}
    def assign(s):
        word = fixed(s)
        check(written.keys().isdisjoint(word),"duplicate selected setting")
        written.update(word)
    for cell,i in zip(circuit,layout["sites"],strict=True):
        raw = model["sites"][i]
        site = table["sites"][i]
        wire = site["pins"]["p"]
        check(site["pins"]==raw["pins"] and fixed(site)==fixed(raw)
              and raw["name"]==site["name"], "bound site")
        assign(site)
        if cell["kind"]=="output":
            check(wire not in terminals,"repeated terminal")
            terminals[wire] = str(cell["inputs"]["I"])
        else:
            check(cell["kind"] in ("input","truth:0"),"source kind")
            drivers[str(cell["outputs"]["O"])] = wire
    groups = model.get("groups",[])
    check(groups==table.get("groups",[]),"compiled groups")
    for group in groups:
        trigger, = group["triggers"]
        active = {model["sites"][i]["name"] for i in layout["sites"]}
        anchor,*members=group["members"]
        check(trigger in active and anchor["site"]==trigger and
              written.get(anchor["bit"])==anchor["value"],"inactive trigger")
        assign(dict(writes=members))
    check(all(p in written and not written[p] for p in model.get("ones",[])),"stale initialization")
    hops = {}
    check(len(drivers)==108 and layout["routes"].keys()==drivers.keys(),"active roots")
    for net,path in layout["routes"].items():
        for hop in path:
            arc = arcs[tuple(hop)]
            assign(arc)
            check(arc["to"] not in hops,"multiple active drivers")
            hops[arc["to"]] = arc["from"],drivers[net]
    visits = Counter()
    for r in rows:
        if r["sink"] not in terminals:
            continue
        check(drivers[terminals[r["sink"]]]==r["root"],"logical driver")
        cursor = r["sink"]
        for step in r["steps"]:
            check(cursor==step["dst"] and hops[cursor]==(step["src"],r["root"]),"physical driver")
            visits[cursor] += 1
            cursor = step["src"]
        check(cursor==r["root"],"incomplete route")
    check(len(terminals)==460-int(case=="prune") and len(hops)==result["switches"]
          and visits.keys()==hops.keys(),"active branch set")
    raw = Path("/",folder,"image.bit").read_bytes()
    image = frames(raw)
    total = sum(int.from_bytes(row,"big").bit_count() for row in image)
    check(total==sum(written.values()) and all(at(image,p)==v for p,v in written.items()),"actual writes")
    return written,raw,image,visits


def tally(written,raw,image,reference,ec,complete):
    check(all(at(reference,p)==v for p,v in written.items()), "reference mismatch")
    different = changes(image,reference)
    check(different.isdisjoint(written),"covered difference")
    high = sum(at(reference,p) for p in different)
    missing = FRAMES*WIDTH*8-len(written)
    check(high==len(different),"extra high")
    equal = sum(raw[i:i+496]==ec[i:i+496] for i in range(6,len(raw),496))
    return dict(active=len(written),ones=sum(written.values()),zeros=len(written)-sum(written.values()),
                missing_high=high,extra_high=len(different)-high, unexplained_zero=missing-high,
                unknown=missing, matching_records=equal, payload_equal=image==reference,
                ec_equal=ec==raw,complete_file_equal=complete==raw)


def audit(result):
    check(Path("/revision.txt").read_text().strip()==sys.argv[1],"producer")
    rows = read("ledger")["rows"]
    placement(rows)
    model = declarations(rows,result)
    complete = Path("/subject.bit").read_bytes()
    reference = parse(complete,"yadan_monitor")
    body = complete.partition(b"\n\n")[2]
    pos = 0
    for _ in range(12):
        pos += 2+int.from_bytes(body[pos:pos+2],"big")//8
    ec = body[pos:pos+624470]
    result.update(revision=sys.argv[1],cases={},board="not_run",timing="not_verified",
                  full_bytes=len(complete),projected_bytes=len(ec),frames=FRAMES,payload=FRAMES*WIDTH*8)
    for case in ("base","prune","restore"):
        written,raw,image,visits = emitted(model,case,rows)
        entry = tally(written,raw,image,reference,ec,complete)
        entry.update(visits=sum(visits.values()), shared_branches=sum(v>1 for v in visits.values()),
                     destinations=len(visits), consumers=460-int(case=="prune"))
        result["cases"][case] = entry
        if case=="base":
            check(len(written)==12707,"base addresses")
            first = written,raw,visits
            result["faults"] = exercise(model,rows,written,raw,image,reference,ec,complete)
        elif case=="prune":
            check(written.items()<=first[0].items() and len(first[0])-len(written)==12,"prune scope")
            check(changes(frames(first[1]),image)=={p for p in first[0].keys()-written.keys() if first[0][p]},
                  "prune changes")
        else:
            check((written,raw,visits)==first, "restoration")
    result["restored"]=True


def exercise(model,rows,written,raw,image,reference,ec,complete):
    check(raw[:6]==ec[:6],"EC header")
    absent = next(iter(changes(image,reference)))
    zero = next(p for p in range(FRAMES*WIDTH*8) if p not in written and not at(reference,p))
    work = deepcopy(model)
    nonempty = [s for s in work["sites"] if s.get("writes")]
    site = next(s for s in nonempty if any(not w["value"] for w in s["writes"]))
    other = next(s for s in nonempty if s!=site)
    item = next(w for w in site["writes"] if not w["value"])
    def ownership():
        for a,b in zip(model["sites"],work["sites"],strict=True):
            check(fixed(a)==fixed(b),"wrong station request")
    results = [reject("projection",frames,raw[:-496]),reject("projection",frames,complete)]
    site["writes"].remove(item)
    results.append(reject("wrong station request",ownership))
    other["writes"].append(item)
    results.append(reject("wrong station request",ownership))
    other["writes"].pop()
    site["writes"].append(item)
    ownership()
    for position,value in ((absent,True),(zero,False)):
        site["writes"].append(dict(bit=position,value=value))
        results.append(reject("wrong station request",ownership))
        site["writes"].pop()
    item["value"] = True
    results.append(reject("wrong station request",ownership))
    item["value"] = False
    ownership()
    return results


if __name__=="__main__":
    report = {}
    try:
        audit(report)
    finally:
        print(json.dumps(report,indent=2))
