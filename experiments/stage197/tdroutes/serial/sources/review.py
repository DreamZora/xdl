"""Verify calibrated predecessors without exposing the target image to the selector fit."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

import alias
import conductors
from divider_witness import wire
from frames import check
import gaps
from inspect_routes import key
import learn
from measure import compare, read, terminals
from options import cases, rows
from pins import at, changes
from readback import reject
from tiles import split
from witness import resolves


def graph(cases, plans):
    groups = {name:[Path("/history",case) for case in files]
              for name, files in (("plans",cases[:54]), ("fit",cases[54:162]), ("review",cases[162:]))}
    check(len(set(cases)) == len(cases) == 233 and "yadan_monitor/timing-23" not in cases, "history")
    edits = [Path("/requested",label+".pnl") for label in plans["edited"]]
    nodes, incoming = alias.graph(Path("/serial.pnl").read_text(), dict(groups, edits=edits))
    evidence = {name:alias.evidence(files,nodes,incoming) for name,files in groups.items()}
    return nodes, incoming, evidence


def base(locate, dst):
    x,y,_ = split(dst)
    return locate(f"x{x}y{y}z0")[0]


def history_codes(index, wanted, profiles, locate):
    """Keep *all* measured words, including unsupported/rare ones, for collision checks."""
    codes = defaultdict(lambda:defaultdict(set))
    fields = index["positions"]
    wider = {p.stem:json.loads(p.read_bytes()) for p in (Path("/e5.json"),Path("/a0.json")) if p.exists()}
    check(len(wider["e5"]["fields"])==17, "E5 width")
    for name in {item["name"] for item in wanted}:
        if name in wider:
            added = wider[name]["fields"]
            check(set(fields[name]) < set(added), "new selector bits missing")
            old = [added.index(d) for d in fields[name]]
            fields[name] = added
        else:
            for source, values in profiles[name].items():
                codes[name][source].add(tuple(values[d] for d in fields[name]))
        for source,i,net,dst,word in index["rows"][name]:
            if name in wider:
                data = Path("/archive",f"{i}.bin").read_bytes()
                addresses = [base(locate,dst)+d for d in fields[name]]
                bits = [(data[a//8] >> (7-a%8)) & 1 for a in addresses]
                check([bits[i] for i in old] == word, "previous projection")
                word = bits
                for item in wanted:
                    if name==item["name"] and tuple(source)==item["key"] and dst in item["sites"]:
                        record, = [s for s in item["sites"][dst] if s[:2]==[i,net]]
                        record[2] = bits
            codes[name][tuple(source)].add(tuple(word))
        if name in wider:
            for source,word in wider[name]["observed"]:
                check(codes[name][tuple(source)]=={tuple(word)}, "new observations")
            for source, word in profiles[name].items():
                check(source in codes[name] and all(
                    [value[i] for i in old]==[word[d] for d in sorted(word)] for value in codes[name][source]),
                    "known choices")
    return codes


def detours(plans, index, wanted, locate, graph, codes, report):
    nodes, incoming, evidence = graph
    restored = {}
    blocked = set(cases())
    changed = []
    for case,label in plans["restore"].items():
        i = index["cases"].index(case)
        prior, image = read(label, "yadan_monitor")
        check(b"".join(image)==Path("/archive",f"{i}.bin").read_bytes(), "restore difference")
        restored[case] = prior,image
    for label,info in plans["edited"].items():
        entry = wanted[info["index"]]
        pivot, net = info["pivot"],info["net"]
        check(pivot not in blocked and pivot not in entry["sites"], "location not independent")
        prior, original = restored[info["case"]]
        current, image = read(label, "yadan_monitor")
        check(prior.keys()==current.keys() and [n for n in prior if prior[n]!=current[n]]==[net],
              "other network changed")
        check(terminals(prior[net])==terminals(current[net]), "terminal changed")
        src, = [a for a,b in current[net] if b==pivot]
        check(key(src,pivot)==(entry["name"],entry["key"]), "unexpected spelling")
        options = conductors.possible(src,{b for _,b in current[net]},nodes,incoming[pivot])
        if len(options)>1 and src not in nodes:
            # Same-net branches may also reach this switch. Each independent
            # cohort must identify the one driver for the named exit here.
            for cohort in evidence.values():
                matches = {wire(pivot,p) for p in cohort[entry["key"]]}
                check([v for v in incoming[pivot] if v in matches]==[wire(pivot,entry["path"])],
                      "ambiguous shared route "+label)
            options = [s for s in options if s==wire(pivot,entry["path"])]
            report["shared_branches"] = report.get("shared_branches",0)+1
        check(options==[wire(pivot,entry["path"])], "uncertain physical driver "+label)
        count = len(changes(original,image))
        check(count>0, "no changed bits")
        changed.append(count)
        for a,b in current[net]:
            name,k = key(a,b)
            if name not in codes:
                continue
            bits = [at(image,base(locate,b)+d) for d in index["positions"][name]]
            codes[name][k].add(tuple(bits))
            if b==pivot:
                entry["sites"][b] = [[label,net,bits]]
    report.update(restored=len(restored), detours=len(changed), changes=[min(changed),max(changed)] if changed else [])


def candidates(dst, codes, graph):
    """Group matching labels only when the same actual driver is proven in all cohorts."""
    nodes,incoming,evidence = graph
    unique = defaultdict(set)
    for name, words in codes.items():
        for word in words:
            unique[word].add(name)
    rows, mapping = [], {}
    for word,keys in sorted(unique.items()):
        sources = set(incoming[dst])
        for k in keys:
            direct = wire(dst,k)
            if direct in nodes:
                sources &= {direct}
            for cohort in evidence.values():
                sources &= {wire(dst,p) for p in cohort[k]}
        if len(keys)>1 and len(sources)==1:
            source, = sources
            proof = dict(target=dst,source=source,arcs=incoming[dst],code=word,
                         direct={k for k in keys if wire(dst,k) in nodes},
                         evidence={k:{name:set(records[k]) for name,records in evidence.items()} for k in keys})
            if resolves(proof,dst,source,{k:word for k in keys},word,incoming[dst]):
                rows.append(word)
                mapping[word] = source
                continue
        rows.extend([word]*len(keys))
        if len(keys)==1 and len(sources)==1:
            mapping[word] = next(iter(sources))
    return rows, mapping


def check_driver(src, incoming, count):
    check(incoming.count(src)==count==1,"not unique")


def check_pairs(result):
    plans = json.loads(Path("/requested/plans.json").read_bytes())
    check(len(plans["edited"])==6 and len(plans["restore"])==3, "pair count")
    tested = json.loads(Path("/a0.json").read_bytes())
    index = json.loads(Path("/index.json").read_bytes())
    old = [tested["fields"].index(d) for d in index["positions"]["a0"]]
    index["positions"]["a0"] = tested["fields"]
    requested = [dict(name="a0",key=(0,0,"n2end6"),path=(0,-2,"n2beg6"),sites={}),
                 dict(name="a0",key=(0,0,"e2mid7"),path=(-1,0,"e2beg7"),sites={})]
    topo = graph(index["cases"],plans)
    _,locate = gaps.install()
    words = {tuple(k):v for k,v in tested["observed"]}
    codes = {"a0":defaultdict(set)}
    detours(plans,index,requested,locate,topo,codes,result)
    same = defaultdict(set)
    for info in plans["edited"].values():
        same[info["case"],info["net"],info["pivot"]].add(info["index"])
    check(len(same)==3 and all(v=={0,1} for v in same.values()),"changed pair")
    blocked = {s["dst"] for row in json.loads(Path("/ledger.json").read_bytes())["rows"]
               for s in row["steps"] if s["dst"].endswith("_a0")}
    blocked.update(dst for src,_,_,dst,_ in index["rows"]["a0"]
                   if tuple(src) in {entry["key"] for entry in requested})
    left,right = requested
    check(len(left["sites"])==3 and left["sites"].keys()==right["sites"].keys()
          and blocked.isdisjoint(left["sites"]), "paired sites")
    for dst in left["sites"]:
        a,b = [item["sites"][dst][0][2] for item in requested]
        check(a!=b and all(a[i]==b[i] for i in old),"old conflict not reproduced")
        compare(words[left["key"]],a)
        compare(words[right["key"]],b)
        reject("changed selector", compare, words[right["key"]],a)
    result.update(pairs=3,old_collisions=3,discriminated=3)


def verify(result):
    index = json.loads(Path("/index.json").read_bytes())
    targets = cases()
    wanted = rows()
    plans = json.loads(Path("/requested/plans.json").read_bytes()) if Path("/vendor").exists() else {
        "restore":{}, "edited":{}}
    if Path("/vendor").exists():
        check(len(plans["edited"])==42 and len(plans["restore"])==7, "detour coverage")
    profiles, locate = gaps.install()
    learn.extend(profiles)
    topo = graph(index["cases"],plans)
    _,incoming,_ = topo
    codes = history_codes(index,wanted,profiles,locate)
    detours(plans,index,wanted,locate,topo,codes,result)
    links, issues, audit = {}, {}, {}
    counters = result["outcomes"] = Counter()
    controls = result["negative"] = Counter()
    for item in wanted:
        owner,k = item["name"],item["key"]
        sites = item["sites"]
        samples = [s for records in sites.values() for s in records]
        files = {case for case,_,_ in samples}
        held = [sample for pos in list(sites)[2:] for sample in sites[pos]]
        for dst in item["targets"]:
            src = targets[dst]["src"]
            check(src == wire(dst,item["path"]) and incoming[dst].count(src)==1, "target source")
            table,mapping = candidates(dst,codes[owner],topo)
            values = codes[owner].get(k,set())
            audit[dst] = dict(sites=len(sites), files=len(files), records=len(samples), held=len(held),
                              words=[[source,list(words)] for source,words in sorted(codes[owner].items())])
            if len(sites)<3 or len(files)<2:
                reason = "too_few"
            elif len(values)!=1:
                reason = "unstable"
            else:
                word = tuple(samples[0][-1])
                check(values=={word} and all(tuple(s[-1])==word for s in samples), "selection mismatch")
                choices = [key for key,words in codes[owner].items() if word in words]
                if not any(word):
                    reason = "zero"
                elif table.count(word)!=1:
                    reason = "same_code"
                elif mapping.get(word)!=src:
                    reason = "driver_unconfirmed"
                else:
                    reason = "alias" if len(choices)>1 else "unique"
                    positions = [base(locate,dst)+d for d in index["positions"][owner]]
                    links[dst] = dict(src=src, writes=list(zip(positions,word,strict=True)),
                                      positions=positions,codes=table)
                    for sample in held:
                        compare(tuple(sample[-1]),word)
                    reject("changed selector", compare, word,(1-word[0],*word[1:]))
                    reject("not unique",check_driver,src,[v for v in incoming[dst] if v!=src],table.count(word))
                    reject("not unique",check_driver,src,incoming[dst],(table+[word]).count(word))
                    check_driver(src,incoming[dst],table.count(word))
                    controls.update(["one_bit","missing_driver","duplicate_code"])
            counters[reason]+=1
            if dst not in links:
                issues[dst]=reason
    collisions, upgrades = {}, {}
    for row in json.loads(Path("/ledger.json").read_bytes())["rows"]:
        for step in row["steps"]:
            dst,src = step["dst"],step["src"]
            owner,k = key(step["alias"],dst)
            if owner not in codes or step["status"] not in ("confirmed","equivalent"):
                continue
            table,mapping = candidates(dst,codes[owner],topo)
            words = codes[owner][k]
            if len(words)!=1 or table.count(next(iter(words)))!=1:
                collisions[dst]=src
            elif owner=="a0" and Path("/a0.json").exists():
                word, = words
                check(mapping.get(word)==src and any(word), "old driver lost")
                positions = [base(locate,dst)+d for d in index["positions"][owner]]
                upgrades[dst] = dict(src=src,writes=list(zip(positions,word,strict=True)),
                                     positions=positions,codes=table)
    result.update(links=len(links), bits=sum(len(v["writes"]) for v in links.values()),
                  conflicts_with_previous=len(collisions))
    with Path("/out/links.json").open("x") as dst:
        json.dump(dict(links=links),dst)
    if Path("/a0.json").exists():
        check(len(upgrades)==5 and not collisions and len(links)==53,"upgraded scope")
        result.update(migrated=len(upgrades), extra_bits=sum(len(v["writes"])-10 for v in upgrades.values()))
        with Path("/out/upgrade.json").open("x") as dst:
            json.dump(dict(upgrades=upgrades),dst)
    with Path("/out/audit.json").open("x") as dst:
        json.dump(dict(evidence=audit,issues=issues,collisions=collisions),dst)


if __name__=="__main__":
    summary = {}
    try:
        if sys.argv[1:]==["check-pairs"]:
            check_pairs(summary)
        else:
            verify(summary)
    finally:
        print(json.dumps(summary,indent=2))
