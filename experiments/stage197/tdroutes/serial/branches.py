"""Recover complete, individually anchored branches without opening the target image."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys
import tomllib

import combine
from frames import check
import gaps
import learn
from model import toml
from tiles import split
from trees import edges


def bridges(nets, locate):
    """A declared feedthrough consumes its exact physical F/G table and all sixteen rows."""
    offsets = json.loads(Path("/fields.json").read_bytes())
    origin = locate("x1y56z0")[0]
    result = {}
    addresses = set()
    for net in nets:
        for listing in re.findall(r"feedthroughs\s*\{([^}]*)\}", net):
            for row in listing.strip().splitlines():
                site,z,letter,lane,out = re.fullmatch(
                    r"(x\d+y\d+)_([0-3])\(([abcd])([01])\.(fx?)\4\)",row.strip()).groups()
                k = str(int(z)*2+int(lane))
                src,dst = site+"_"+letter+k,site+"_"+out+k
                check((src.replace("_","."),dst.replace("_",".")) in edges(net) and dst not in result,
                      "repeated or unconnected feedthrough")
                name = ("F" if out=="f" else "G")+lane
                if name == "F0" and int(z)<2:
                    positions = locate(site+"z"+z)
                else:
                    shift = locate(site+"z0")[0]-origin
                    positions = [p+shift for p in offsets[f"z{z}_{name}"]]
                check(len(set(positions))==16 and addresses.isdisjoint(positions), "borrowed table overlap")
                addresses.update(positions)
                axis = "abcd".index(letter)
                result[dst] = src,{p:(i>>axis)&1 for i,p in enumerate(positions)}
    return result


def terminals(nets):
    destinations, signals, origins = {}, {}, {}
    categories = Counter()
    networks = Counter()
    for index,net in enumerate(nets):
        links = edges(net)
        roots = [(a,b) for a,b in links if ".slice[" in a or ".pad[" in a]
        ends = [(a,b) for a,b in links if ".slice[" in b or ".pad[" in b]
        clocks = [(a,b) for a,b in ends if b.endswith((".clk",".osclk"))]
        if clocks:
            check(len(clocks)==len(ends) and not roots, "mixed clock/data")
            categories["clock"] += len(clocks)
            continue
        if not roots:
            check(any(a.endswith(".gnd") for a,b in links), "no root")
            group, start = "ground", None
        else:
            (a,b), = roots
            if ".pad[" in a:
                group = "external"
            else:
                site,z,pin,lane = re.fullmatch(r"(x\d+y\d+)\.slice\[([0-3])\]\.(f|fx|q)\[([01])\]",a).groups()
                group = "register" if pin=="q" else "logic"
                check(site+"."+pin+str(int(z)*2+int(lane)) == b, "driver electrode")
            start = b.replace(".","_",1)
            check(start not in signals, "multiple drivers")
            signals[start] = "i"+str(index)
        networks[group] += 1
        for src, dest in ends:
            kind = ("pad" if ".pad[" in dest else "reset" if dest.endswith(".sr") else
                    "enable" if dest.endswith(".ce") else "direct_data" if ".mi[" in dest else "logic_input")
            categories[kind] += 1
            if kind in ("direct_data","logic_input"):
                site,z,pin,lane = re.fullmatch(r"(x\d+y\d+)\.slice\[([0-3])\]\.(mi|[abcde])\[([01])\]",dest).groups()
                check(src==site+"."+pin+str(int(z)*2+int(lane)), "terminal electrode")
            key = src.replace(".","_",1)
            check(key not in destinations, "duplicate physical terminal")
            destinations[key] = (group,kind,start,signals.get(start))
            origins[key] = index
    return destinations,signals,origins,categories,networks


def inspect(report):
    stats = json.loads(Path("/sample.json").read_bytes())
    check(stats["case"]["design"]=="yadan_monitor" and stats["case"]["strategy"]=="timing"
          and stats["case"]["seed"]==23 and stats["steps"][0]["exit_code"]==0, "input identity")
    text = Path("/serial.pnl").read_text()
    plans = list(Path("/plans").glob("*/*"))
    check(len(plans)==54 and all("timing-23" != p.name for p in plans), "training separation")
    profiles,locate = gaps.install()
    check(sum(len(next(iter(v.values()))) for v in profiles.values())==1042, "prior positions")
    nets = text.split("\n\tnet ")[1:]
    target,signals,origins,kinds,networks = terminals(nets)
    passes = bridges(nets, locate)
    report.update(input="timing-23", calibration=len(plans), borrowed=len(passes), terminals=kinds,
                  networks=networks, nonclock=len(target))
    # Ground has no programmable driver and is retained in the denominator.
    sample = {n:t for n,t in target.items() if t[2]}
    empty = dict(active={},choices={},passes=passes,signals=signals,target=sample,paths={})
    traces, incoming = combine.trace(text,empty,profiles)
    evidence = profiles, locate, incoming, {}, {}
    plan, first, covered = select(traces,empty,evidence)
    if Path("/extended.json").exists():
        previous = plan
        old = covered
        learn.extend(profiles)
        quantity = len(json.loads(Path("/extended.json").read_bytes()))
        traces, incoming = combine.trace(text,empty,profiles)
        evidence = profiles, locate, incoming, {}, {}
        plan, first, covered = select(traces,empty,evidence)
        overlap = covered & old
        check(all(plan["paths"][n] == previous["paths"][n] for n in overlap) and
              all(plan["active"][n] == previous["active"][n] for n in
                  plan["active"].keys() & previous["active"].keys()),"changed retained path")
        report["review"] = dict(codes=quantity, retained=len(overlap), added=len(covered-old),
                                withdrawn=len(old-covered))
        if Path("/alias.py").exists():
            from witness import identify
            earlier = plan
            proofs = identify(text,traces,profiles,incoming)
            evidence = profiles, locate, incoming, proofs, {}
            plan, first, covered = select(traces,empty,evidence)
            check(earlier["paths"].items() <= plan["paths"].items() and
                  earlier["active"].items() <= plan["active"].items(), "review regression")
            dropped = old-earlier["paths"].keys()
            report["aliases"] = dict(verified=len(proofs), active=len(proofs.keys()&plan["active"].keys()),
                                     added=len(covered-earlier["paths"].keys()),
                                     regained=len(dropped & covered), still_missing=len(dropped-covered))
    first.update({n:"constant" for n,t in target.items() if t[2] is None})
    if sys.argv[1]=="inventory":
        from ledger import export
        export(report,text,traces,target,proofs,covered,evidence)
    check(covered | first.keys() == target.keys(), "missing branch")
    counts = Counter(origins.values())
    attached = Counter(origins[n] for n in covered)
    active = plan["active"]
    report["coverage"] = dict(connected=len(covered), distinct_nets=len(attached),
        complete_nets=sum(counts[k]==v for k,v in attached.items()), total_nets=len(counts),
        causes=Counter(first.values()), length=Counter(len(v) for v in plan["paths"].values()),
        switches=len(active), visits=sum(map(len,plan["paths"].values())),
        shared=sum(v>1 for v in Counter(s for path in plan["paths"].values() for s in path).values()),
        bits=sum(len(word) for _,word in active.values()), borrowed=len(passes.keys() & active.keys()))
    for column,label in enumerate(("by_source","by_target")):
        report[label] = {}
        for kind in sorted({t[column] for t in target.values()}):
            subset = {n for n,t in target.items() if t[column]==kind}
            report[label][kind] = dict(total=len(subset), connected=len(subset&covered),
                reasons=Counter(first[n] for n in subset&first.keys()))
    with Path("/out/gaps.json").open("x") as f:
        json.dump(first,f)
    if Path("/extras").is_dir():
        from integrate import expand
        from ledger import export
        rows = export(report,text,traces,target,proofs,covered,evidence)
        plan["drop"] = omitted(plan)
        expand(report,plan,evidence,rows)
    return plan,evidence


def select(traces, empty, evidence):
    from decode import explain
    profiles,locate,incoming,proofs,boundary = evidence
    plan = dict(empty, active={}, paths={}, choices={})
    first = {}
    reserved = set()
    for sink,trace in traces.items():
        assigned = {}
        for node,(src,alias,status) in trace.items():
            if status=="pass":
                assigned[node] = plan["passes"][node]
            elif status=="confirmed" or status=="ambiguous_code" and node in proofs:
                x,y,name,key = combine.relative(alias,node)
                base = locate(f"x{x}y{y}z0")[0]
                values = {base+p:v for p,v in profiles[name][key].items()}
                check(explain(node,src,values,*evidence)=="confirmed","unknown predecessor")
                assigned[node] = src,values
            else:
                first[sink] = status
                break
        else:
            check(assigned and src==plan["target"][sink][2], "wrong root")
            plan["paths"][sink] = list(assigned)
            for dst,entry in assigned.items():
                if dst in plan["active"]:
                    check(plan["active"][dst]==entry,"branch disagreement")
                    continue
                source,word = entry
                check(reserved.isdisjoint(word),"overlap")
                reserved.update(word)
                plan["active"][dst] = entry
                plan["choices"][dst] = {source:word}
    return plan,first,set(plan["paths"])


def omitted(plan):
    if "drop" in plan:
        return plan["drop"]
    usage = Counter(name for branch in plan["paths"].values() for name in branch)
    return min(dst for dst,trail in plan["paths"].items()
               if usage[dst]==1 and any(usage[n]>1 for n in trail))


def binding(plan):
    drivers = sorted({plan["target"][dst][2] for dst in plan["paths"]})
    ports = {wire:"src"+str(i) for i,wire in enumerate(drivers)}
    ports.update({dst:"sink"+str(i) for i,dst in enumerate(sorted(plan["paths"]))})
    return drivers, ports


def prepare(plan):
    drivers,ports = binding(plan)
    recipe = tomllib.loads(Path("/window.toml").read_text())
    record = dict(schema=2,part="observed_serial",package="internal_pins",revision="serial-1",
                  requires=["routing","frames"],bits=recipe["bits"],recipe=recipe["recipe"],
                  wires=sorted(set(drivers) | plan["active"].keys()),resources=sorted(ports.values()),
                  modes=dict(entry=dict(role="input",output="p"),exit=dict(role="output",input="p")),
                  sites=[],switches=[],pools={})
    for key,pad in ports.items():
        x,y,_ = split(key)
        mode = "entry" if key in drivers else "exit"
        site = dict(name=pad, mode=mode, x=x, y=y, pins=dict(p=key), pad=pad, resources=[pad])
        if key.endswith("_hard_gnd"):
            record["modes"]["ground"] = dict(role="fixed", inputs=[], output="p", truth="0")
            site["mode"] = "ground"
            del site["pad"]
        if "constant" in plan and key==plan["constant"]["root"]:
            fixed = plan["constant"]
            record["modes"]["constant"] = dict(role="fixed",inputs=[],output="p",truth=str(fixed["value"]))
            site["mode"] = "constant"
            del site["pad"]
            site["writes"] = [dict(bit=p,value=bool(v)) for p,v in fixed["writes"]]
        writes = [dict(bit=p,value=bool(v)) for owner in ("pads","sites")
                  for p,v in plan.get(owner,{}).get(key,{}).items()]
        if writes:
            site["writes"] = writes
        record["sites"].append(site)
    excluded = omitted(plan)
    peripheral = plan.get("peripheral")
    if peripheral:
        trigger = peripheral["trigger"]
        p,v = next(iter(plan["pads"][trigger].items()))
        group = dict(name="serial_board",triggers=[ports[trigger]],
                     members=[dict(site=ports[trigger],bit=p,value=bool(v))])
        record["groups"] = [group]
        record["requires"].append("groups")
        for key in ("device","unused"):
            record["resources"].append(key)
            group["members"].extend(dict(resource=key,bit=p,value=bool(v))
                                    for p,v in peripheral[key].items())
        # Deliberately contrary starting values expose missing zero writes.
        record["ones"] = sorted(peripheral["unused"])
    for i,dst in enumerate(sorted(plan["active"])):
        src,values = plan["active"][dst]
        item = {"name":"branch"+str(i), "from":src, "to":dst,
                "writes":[dict(bit=p,value=bool(v)) for p,v in sorted(values.items())]}
        if peripheral and dst in peripheral["clock"]:
            item["writes"].extend(dict(bit=p,value=bool(v)) for p,v in peripheral["clock"][dst].items())
        if dst in plan["passes"]:
            pool = "pass_"+dst
            record["pools"][pool]=1
            item["claims"]={pool:1}
        record["switches"].append(item)
        if dst == excluded:
            cut = item["name"]
    with Path("/out/device.toml").open("x") as f:
        for k,v in record.items():
            print(k+"="+toml(v),file=f)
    inputs = [w for w in drivers if not w.endswith("_hard_gnd") and w!=plan.get("constant",{}).get("root")]
    for name in ("base","prune","cut"):
        outputs = sorted(plan["paths"].keys()-({excluded} if name=="prune" else set()))
        board = dict(part=record["part"],package=record["package"],
                     pins={ports[w]:ports[w] for w in inputs+outputs})
        if name == "cut":
            board["disabled_switches"] = [cut]
        else:
            args = ["in "+ports[w]+": bit" for w in inputs] + ["out "+ports[w]+": bit" for w in outputs]
            with Path("/out",name+".xum").open("x") as f:
                print("module branches(\n    "+",\n    ".join(args)+"\n) {",file=f)
                for dst in outputs:
                    root = plan["target"][dst][2]
                    rhs = "0" if root.endswith("_hard_gnd") else ports[root]
                    if root == plan.get("constant",{}).get("root"):
                        rhs = str(plan["constant"]["value"])
                    print("    drive "+ports[dst]+" = "+rhs, file=f)
                print("}",file=f)
        with Path("/out",name+".json").open("x") as f:
            json.dump(board,f)


def main(stats):
    plan,evidence = inspect(stats)
    if sys.argv[1]=="inventory":
        return
    if sys.argv[1]=="prepare":
        prepare(plan)
    else:
        from serial_check import verify
        verify(stats,plan,evidence,binding(plan),omitted(plan))


if __name__=="__main__":
    stats = {}
    try:
        main(stats)
    finally:
        print(json.dumps(stats,indent=2))
