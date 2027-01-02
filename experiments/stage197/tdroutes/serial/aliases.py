"""Prove all alias spellings against each non-target layout cohort separately."""
from pathlib import Path

import alias
from divider_witness import wire
from frames import check
from tiles import split

GROUPS = {"plans":54,"fit":108,"review":71}


def identify(text, traces, profiles, incoming):
    groups = {name:sorted(Path("/"+name).glob("*/*")) for name in GROUPS}
    files = [f.parts[2:] for cohort in groups.values() for f in cohort]
    check(len(set(files))==len(files)==233 and ("yadan_monitor","timing-23") not in files and
          {k:len(v) for k,v in groups.items()}==GROUPS, "cohort membership")
    nodes, graph = alias.graph(text,groups)
    observed = {label:alias.evidence(group,nodes,graph) for label,group in groups.items()}
    proofs = {}
    for chain in traces.values():
        for dst,(src,spelling,status) in chain.items():
            if status != "ambiguous_code":
                continue
            x,y,name = split(dst)
            check(graph[dst]==incoming[dst], "different physical edges")
            codes = profiles[name]
            word = codes[alias.relative(spelling,x,y)]
            if not any(word.values()):
                continue
            matches = {k for k,v in codes.items() if v==word}
            proof = dict(target=dst,source=src,arcs=graph[dst],code=word,
                         direct={key for key in matches if wire(dst,key) in nodes},
                         evidence={k:{name:set(records[k]) for name,records in observed.items()}
                                   for k in matches})
            if resolves(proof,dst,src,codes,word,incoming[dst]):
                check(proofs.setdefault(dst,proof)==proof,"changed predecessor")
    return proofs


def resolves(proof, target, source, codes, observed, incoming):
    if not proof or target!=proof["target"] or source!=proof["source"] or observed!=proof["code"]:
        return False
    if sorted(proof["arcs"])!=sorted(incoming) or incoming.count(source)!=1:
        return False
    matches = {k for k,v in codes.items() if v==observed}
    if len(matches)<2 or proof["evidence"].keys()!=matches:
        return False
    for key,groups in proof["evidence"].items():
        if groups.keys()!=GROUPS.keys() or (key in proof["direct"] and wire(target,key)!=source):
            return False
        for records in groups.values():
            options = {wire(target,p) for p in records}
            if [node for node in incoming if node in options]!=[source]:
                return False
    return True
