"""Recover actual borrowed inputs, exit enables and MI3 at the phased implementation boundary."""
from collections import Counter
import json
from pathlib import Path
import sys

from exits import switches, word
from fanout import flip
from frames import check, parse
from longline import read, lookup
from ownership import identify, endpoints
from pins import at, changes
from projection import frames
from readback import reject
from tiles import split


def upgraded(frame,ref):
    actual = [at(frame,p) for p in ref["positions"]]
    check(ref["codes"].count(actual)==1 and actual==[v for _,v in ref["writes"]], "changed MI3")


def active(root):
    records=read(root/"report.json")
    check(records["implementation"]=="native" and records["status"]=="ok","native")
    bindings=records["device_bindings"]
    wires=bindings["wires"]
    hops={(s["from"],s["index"]):s for s in bindings["switches"]}
    branches={}
    for path in read(root/"layout.json")["routes"].values():
        for edge in path:
            hop=hops[tuple(edge)]
            dst=wires[hop["to"]]
            check(branches.setdefault(dst,hop)==hop,"reused branch")
    return branches,wires


def validate(report):
    _,locate=lookup()
    passes,used=switches()
    fields=read("/fields.json")
    controls=read("/exits.json")["exits"]
    check(controls.keys()==passes.keys(),"activation list")
    (electrode,ref),=read("/extra.json")["upgrades"].items()
    previous=frames(Path("/previous.bit").read_bytes())
    td=parse(Path("/target.bit").read_bytes(),"yadan_monitor")
    new={point for ((point,v),) in controls.values() if v==1}
    new.add(ref["positions"][-1])
    check(len(new)==11 and used.isdisjoint(new),"overlap")
    negatives=report["rejected"]=Counter()
    negatives[reject("changed MI3",upgraded,previous,ref)]+=1
    for dst,edge in passes.items():
        pin=split(edge["from"])[2][0]
        _,rows=endpoints(dst,locate,fields)
        ((position,_),)=controls[dst]
        identify(td,position,rows,pin)
        negatives[reject("pass disabled",identify,previous,position,rows,pin)] += 1
    upgraded(td,ref)
    report["cases"]={}
    for name in ("base","prune","restore"):
        root=Path("/actual",name)
        branches,wires=active(root)
        transfer=(root/"image.bit").read_bytes()
        frame=frames(transfer)
        coverage=0
        for dst,edge in passes.items():
            if dst not in branches:
                check(name=="prune","missing switch")
                continue
            pin=split(edge["from"])[2][0]
            _,rows=endpoints(dst,locate,fields)
            hop=branches[dst]
            ((position,_),)=controls[dst]
            check(hop["claims"]==edge["claims"] and wires[hop["from"]]==edge["from"],"different owner")
            check(len(hop["writes"])==17 and word(hop)==(word(edge)|{position:1}),"changed pass")
            identify(frame,position,rows,pin)
            coverage+=17
            if name=="base":
                for point,reason in [(position,"pass disabled"),(rows[0],"pass truth")]:
                    damaged=flip(transfer,point)
                    check(changes(frame,damaged)=={point},"fault")
                    negatives[reject(reason,identify,damaged,position,rows,pin)] += 1
                for other in "abcd":
                    if other!=pin:
                        negatives[reject("pass truth",identify,frame,position,rows,other)] += 1
                identify(frame,position,rows,pin)
        if electrode in branches:
            hop=branches[electrode]
            check(wires[hop["from"]]==ref["src"] and word(hop)==dict(ref["writes"]),"different MI3")
            upgraded(frame,ref)
            coverage+=4
        if name=="base":
            initial=transfer
            delta=changes(frame,previous)
            check(new<=delta and delta.isdisjoint(used),"missing new or changed prior field")
            for point in ref["positions"]:
                negatives[reject("changed MI3",upgraded,flip(transfer,point),ref)] += 1
            upgraded(frame,ref)
        if name=="restore":
            check(initial==transfer,"recovery")
        check(coverage==174 or name=="prune","missing field")
        report["cases"][name]=dict(read=coverage, active_exits=len(controls.keys()&branches.keys()),
                                  mi3=electrode in branches)
    report["additional"]=len(new)
    report["restored"]=True


if __name__=="__main__":
    summary={}
    try:
        validate(summary)
    finally:
        print(json.dumps(summary,indent=2))
