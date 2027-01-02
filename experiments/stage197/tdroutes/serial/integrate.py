"""Join independently measured contributions without promoting fragments to complete paths."""
from collections import Counter, defaultdict
from copy import deepcopy
import json
from pathlib import Path

from combine import relative
from decode import explain
from fanout import flip
from frames import check
from pins import at
from projection import frames
from readback import reject
from routes import read_pass
from tiles import split


def load():
    links, pads, upgrades, exits = {}, {}, {}, {}
    for path in sorted(Path("/extras").glob("*.json")):
        data = json.loads(path.read_bytes())
        for dst, ref in data.get("links",{}).items():
            check(dst not in links, "repeated contribution")
            links[dst] = ref
        for wire, entries in data.get("pads",{}).items():
            check(wire not in pads and len(entries)==len(dict(entries)), "repeated pad")
            pads[wire] = dict(entries)
        for dst,ref in data.get("upgrades",{}).items():
            check(dst not in upgrades,"repeated upgrade")
            upgrades[dst] = ref
        for dst,fields in data.get("exits",{}).items():
            check(dst not in exits and len(fields)==len(dict(fields))==1,"repeated table exit")
            exits[dst] = dict(fields)
    return links,pads,upgrades,exits


def perimeter(plan, rows, used):
    controls = json.loads(Path("/periphery.json").read_bytes())
    roots = {row["root"] for row in rows if row["kind"]=="clock"}
    clock, = roots
    check(clock in plan["pads"] and plan["pads"][clock],"no clock trigger")
    for name in ("device","unused"):
        group = controls[name]
        fields = dict(group)
        check(len(group)==len(fields)>0 and set(fields.values())=={int(name=="device")}
              and used.isdisjoint(fields), "peripheral conflict")
        used.update(fields)
        controls[name] = fields
    paths = [plan["paths"][row["sink"]] for row in rows if row["kind"]=="clock"]
    for dst,fields in controls["clock"].items():
        requirement = dict(fields)
        check(dst in plan["active"] and all(dst in path for path in paths) and len(paths)==47,
              "not a shared trunk")
        check(used.isdisjoint(requirement) and len(fields)==len(requirement) and
              set(requirement.values())=={1},"trunk overlap")
        used.update(requirement)
        controls["clock"][dst] = requirement
    if Path("/contact.json").exists():
        extra = json.loads(Path("/contact.json").read_bytes())["clock"]
        check(len(extra)==1,"expected one independently observed branch")
        for dst,fields in extra.items():
            paths = [r for r in rows if dst in plan["paths"][r["sink"]]]
            check(len(paths)==1 and paths[0]["kind"]=="clock" and ".osclk" in paths[0]["id"] and
                  dst not in controls["clock"] and not plan["active"][dst][1], "wrong output branch")
            check(len(fields)==1 and fields[0][1]==1 and fields[0][0] not in used, "branch overlap")
            controls["clock"][dst] = dict(fields)
            used.update(dict(fields))
    controls["trigger"] = clock
    plan["peripheral"] = controls
    return dict(device=len(controls["device"]), unused=len(controls["unused"]),
                shared=sum(len(v) for v in controls["clock"].values()))


def exclude_controls(links,locate):
    """Mode fields can track activity without belonging to a routing selector."""
    groups = json.loads(Path("/site-controls.json").read_bytes())
    controls = {p for group in groups.values() for options in group.values()
                for choice in options.values() for p,_ in choice}
    removed = 0
    for dst,ref in links.items():
        x,y,name = split(dst)
        if name!="e5":
            continue
        base = locate(f"x{x}y{y}z0")[0]
        positions = ref["positions"]
        keep = [i for i,p in enumerate(positions) if p-base not in controls]
        check(len(keep)==11 and len(positions)==17, "E5 extent")
        ref["positions"] = [positions[i] for i in keep]
        ref["codes"] = [[word[i] for i in keep] for word in ref["codes"]]
        ref["writes"] = [[p,v] for p,v in ref["writes"] if p-base not in controls]
        check(any(v for _,v in ref["writes"]), "selection no longer identifiable")
        removed += len(positions)-len(keep)
    return removed


def extension(step, ref, incoming):
    dst,src = step["dst"],step["src"]
    check(ref["src"]==src and src is not None and ref.get("alias",step["alias"])==step["alias"],
          "wrong physical predecessor")
    arcs = incoming[dst].count(src)
    if step["status"]=="parallel":
        options = ref["parallel"]
        check(arcs==len(options)>1 and step["alias"] in options and
              len(set(map(tuple,options.values())))==arcs, "uncertain parallel edge")
    elif step["owner"]=="clock":
        row = incoming[dst]
        if not row:
            check(split(dst)[2].startswith(("vpbx","gckiob_","hpspx","gclkiob_","hspx","gckio","vpmx","vtk")),
                  "missing clock edge")
        elif split(dst)[2].startswith(("gclk","iovpbx")):
            check(row == [src.split("_")[0]+"_"+src],"scoped clock source")
        else:
            check(arcs==1,"ambiguous clock edge")
    else:
        check(arcs==1,"missing arc")
    if ref.get("fixed"):
        check(not any(k in ref for k in ("codes","positions","writes","parallel")), "coded fixed route")
        return {}
    positions = ref["positions"]
    values = dict(ref["writes"])
    check(len(positions)==len(values)==len(ref["writes"])>0 and values.keys()==set(positions) and
          all(0<=p<1259*3904 for p in positions), "bad field positions")
    check(all(len(c)==len(values) and set(c)<={0,1} for c in ref["codes"]), "bad candidate")
    actual = [values[p] for p in positions]
    check(ref["codes"].count(actual)==1,"ambiguous code")
    if step["status"]=="parallel":
        check(options[step["alias"]]==actual and all(ref["codes"].count(c)==1 for c in options.values()),
              "wrong parallel code")
    return values


def constant(plan, item, incoming, used):
    root,sink,trail = item["root"],item["sink"],item["trail"]
    check(root not in plan["signals"] and set(trail).isdisjoint(plan["active"]) and
          trail[-1]==sink and item["links"].keys()==set(trail), "occupied replacement")
    positions = dict(item["writes"])
    check(len(positions)==len(item["writes"])==16 and item["value"] in (0,1) and
          set(positions.values())=={item["value"]}, "not a constant table")
    check(used.isdisjoint(positions),"overlapping constant")
    used.update(positions)
    graph = defaultdict(list)
    with Path("/full.dmp").open() as file:
        for line in file:
            source,sep,dests = line.partition(":")
            if sep and source.startswith("x"):
                for d in dests.split():
                    if d in item["links"]:
                        graph[d].append(source)
    added = 0
    for src,dst in zip([root,*trail[:-1]],trail,strict=True):
        ref = item["links"][dst]
        check([a for a in graph[dst] if a in [root,*trail]]==[src],"ambiguous constant arc")
        incoming[dst] = graph[dst]
        step = dict(src=src,dst=dst,alias=ref["alias"],owner="constant",status="additional")
        values = extension(step,ref,incoming)
        check(used.isdisjoint(values) and values,"constant conductor overlap")
        plan["active"][dst] = src,values
        plan["choices"][dst] = {src:values}
        plan["extras"][dst] = step,ref
        used.update(values)
        added+=len(values)
    plan["target"][sink] = "constant","direct_data",root,root
    plan["paths"][sink] = list(reversed(trail))
    plan["signals"][root] = root
    plan["constant"] = item
    return dict(value=item["value"],table=len(positions), fields=added,steps=len(trail),
                terminals=len(plan["paths"]),total=len(used))


def expand(report, plan, evidence, rows):
    profiles, locate, incoming, proofs, _ = evidence
    links,pads,upgrades,exits = load()
    if Path("/site-controls.json").exists():
        report["excluded_mode_positions"] = exclude_controls(links,locate)
    branches = {}
    requests = {}
    nets = defaultdict(list)
    origin = {}
    for row in rows:
        nets[row["net"]].append(row["sink"])
        origin[row["sink"]] = row
        for step in row["steps"]:
            if step["owner"]:
                requests[step["dst"]] = step
    check(links.keys()<=requests.keys(), "undeclared contribution")
    for dst,ref in links.items():
        branches[dst] = extension(requests[dst],ref,incoming)
    pending = {}
    before = set(plan["paths"])
    plan["extras"] = {}
    by_kind = defaultdict(Counter)
    for row in rows:
        sink = row["sink"]
        kind = by_kind[row["kind"]]
        kind["total"]+=1
        unresolved = {s["dst"]:s["status"] for s in row["steps"] if s["owner"] and s["dst"] not in links}
        if unresolved:
            pending[sink]=unresolved
            continue
        kind["connected"]+=1
        if sink in before:
            continue
        root = row["root"]
        plan["signals"][root] = root
        plan["target"][sink] = (row["group"],row["kind"],root,root)
        trail = plan["paths"][sink] = []
        for step in row["steps"]:
            dst,src = step["dst"],step["src"]
            trail.append(dst)
            if step["owner"]:
                fields = branches[dst]
                plan["extras"][dst] = (step,links[dst])
                if "polarity" in links[dst]:
                    check(links[dst]["polarity"]==row["polarity"]=="CLK", "clock polarity")
            elif step["status"]=="pass":
                check(plan["passes"][dst][0]==src,"borrowed input")
                fields = plan["passes"][dst][1]
            else:
                x,y,name,key = relative(step["alias"],dst)
                base = locate(f"x{x}y{y}z0")[0]
                fields = {base+p:v for p,v in profiles[name][key].items()}
                check(explain(dst,src,fields,*evidence)=="confirmed","changed source")
            check(plan["active"].setdefault(dst,(src,fields))==(src,fields),"shared route disagreement")
            plan["choices"][dst] = {src:fields}
    terminals = plan["paths"].keys()
    steps = {s["dst"]:s for row in rows for s in row["steps"]}
    plan["widened"] = {}
    upgrade_bits = 0
    for dst,ref in upgrades.items():
        check(dst in plan["active"] and dst not in plan["passes"],"inactive upgrade")
        step = steps[dst]
        values = extension(step,ref,incoming)
        src,old = plan["active"][dst]
        check(src==step["src"] and old.items()<values.items(),"invalid field expansion")
        plan["widened"][dst] = values.keys()-old.keys()
        plan["extras"][dst] = step,ref
        plan["active"][dst] = src,values
        plan["choices"][dst] = {src:values}
        upgrade_bits += len(values)-len(old)
    check(exits.keys() <= plan["passes"].keys() & plan["active"].keys(),"unused table exit")
    plan["exits"] = exits
    for dst,word in exits.items():
        src,old = plan["active"][dst]
        check(old.keys().isdisjoint(word) and len(old)==16 and set(word.values())=={1},
              "exit is not a separate activation")
        plan["active"][dst] = src,old|word
        plan["choices"][dst] = {src:old|word}
    signals = {plan["target"][s][2] for s in terminals}
    check(pads.keys() <= ({row["root"] for row in rows} | origin.keys()),"unknown pad")
    plan["pads"] = {k:v for k,v in pads.items() if k in terminals or k in signals}
    if Path("/functions.json").exists():
        from serial_sites import attach
        report["sites"] = attach(plan,rows)
    used = set()
    for values in [v for _,v in plan["active"].values()]+[
            v for group in ("pads","sites") for v in plan.get(group,{}).values()]:
        check(used.isdisjoint(values) and set(values.values())<={0,1},"overlapping selector or pad")
        used.update(values)
    check(len(terminals)+len(pending)==460 and len(before)==280,"coverage ledger")
    if Path("/periphery.json").exists():
        check(len(terminals)==460, "incomplete graph")
        report["peripheral"] = perimeter(plan,rows,used)
    classes = Counter()
    for net,pins in nets.items():
        covered = len(set(pins)&terminals)
        label = "clock" if origin[pins[0]]["kind"]=="clock" else "nonclock"
        if covered:
            classes[label+"_represented"]+=1
        if covered==len(pins):
            classes[label+"_complete"]+=1
    with Path("/out/pending.json").open("x") as f:
        json.dump(pending,f,indent=2)
    report["integrated"] = dict(terminals=len(terminals), pending=len(pending), added=len(terminals)-280,
        steps=len(plan["active"]), nets=len(signals), classes=classes, by_kind=by_kind,
        fields=len(used), pad_bits=sum(map(len,plan["pads"].values())),
        borrowed=len(plan["active"].keys() & plan["passes"].keys()),
        contributed=len(links), selected=len(plan["extras"]), fixed=sum(not v for _,v in plan["active"].values()),
        upgrades=len(upgrades), added_to_prior=upgrade_bits, exits=len(exits),
        missing=Counter(v for d in pending.values() for v in d.values()))
    if Path("/constant.json").exists():
        check(len(terminals)==460 and plan.get("sites"),"unfinished original")
        item = json.loads(Path("/constant.json").read_bytes())["constant"]
        report["variant"] = constant(plan,item,incoming,used)


def decode(plan, image, evidence):
    sources, values = {}, {}
    for sink, path in plan["paths"].items():
        dst = sink
        walked = []
        while dst not in plan["signals"]:
            check(dst not in walked and dst in plan["choices"],"open or cyclic")
            walked.append(dst)
            if dst in plan["passes"]:
                bits = read_pass(image,*plan["passes"][dst])
                bits.update({p:at(image,p) for p in plan.get("exits",{}).get(dst,{})})
            else:
                bits = {p:at(image,p) for p in next(iter(plan["choices"][dst].values()))}
            matching = [k for k,v in plan["choices"][dst].items() if bits==v]
            check(len(matching)==1,"unrecognized or duplicate selector")
            src, = matching
            if dst in plan["extras"]:
                step,ref = plan["extras"][dst]
                if dst in plan["widened"] and step["status"] in ("confirmed","equivalent"):
                    earlier = {p:v for p,v in bits.items() if p not in plan["widened"][dst]}
                    check(explain(dst,src,earlier,*evidence)=="confirmed","insufficient evidence")
                check(src==step["src"] and bits==extension(step,ref,evidence[2]),"extra code")
            elif dst not in plan["passes"]:
                check(explain(dst,src,bits,*evidence)=="confirmed","insufficient evidence")
            if dst not in sources:
                check(values.keys().isdisjoint(bits),"reused fields")
                values.update(bits)
                sources[dst]=src
            check(sources[dst]==src,"branch conflict")
            dst=src
        check(dst==plan["target"][sink][2],"wrong electrode")
        check(path==walked,"route changed")
    check(sources.keys()==plan["active"].keys(),"unused commitment")
    for fields in plan["pads"].values():
        check({p:at(image,p) for p in fields}==fields, "pad setting")
        values.update(fields)
    for fields in plan.get("sites",{}).values():
        check({p:at(image,p) for p in fields}==fields, "site setting")
        values.update(fields)
    if "peripheral" in plan:
        controls = plan["peripheral"]
        for fields in [controls["device"],controls["unused"],*controls["clock"].values()]:
            check({p:at(image,p) for p in fields}==fields, "peripheral setting")
            values.update(fields)
    if "constant" in plan:
        for p,v in plan["constant"]["writes"]:
            check(at(image,p)==v,"constant table")
            values[p] = v
    return sources,values


def faults(plan, raw, evidence):
    image = frames(raw)
    count = Counter()
    for dst,(step,ref) in plan["extras"].items():
        if ref.get("fixed"):
            continue
        if dst in plan["widened"]:
            pos = min(plan["widened"][dst])
        else:
            pos = ref["positions"][0]
        reject("unrecognized or duplicate selector",decode,plan,flip(raw,pos),evidence)
        count["corrupt"]+=1
        wrong = deepcopy(ref)
        wrong["codes"].append([dict(wrong["writes"])[p] for p in wrong["positions"]])
        reject("ambiguous code",extension,step,wrong,evidence[2])
        count["duplicated"]+=1
    for fields in plan["pads"].values():
        reject("pad setting",decode,plan,flip(raw,next(iter(fields))),evidence)
        count["pads"]+=1
    for fields in plan["exits"].values():
        reject("unrecognized or duplicate selector",decode,plan,flip(raw,next(iter(fields))),evidence)
        count["exits"]+=1
    for fields in plan.get("sites",{}).values():
        reject("site setting",decode,plan,flip(raw,next(iter(fields))),evidence)
        count["site_outputs"]+=1
    for p,_ in plan.get("constant",{}).get("writes",[]):
        reject("constant table",decode,plan,flip(raw,p),evidence)
        count["constant_rows"]+=1
    check(decode(plan,frames(raw),evidence)==decode(plan,image,evidence),"restoration")
    return count
