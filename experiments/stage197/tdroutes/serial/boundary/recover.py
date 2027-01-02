"""Read the target only after links are frozen; never return revised field candidates."""
from collections import Counter
import json
from pathlib import Path

from fanout import flip
from frames import check, parse
from longline import read
from pins import at, changes
from projection import frames
from readback import reject


def decode(image, ref):
    expected = [v for _,v in ref["writes"]]
    actual = [at(image,p) for p in ref["positions"]]
    check(actual==expected, "mismatched code")
    check(ref["codes"].count(actual)==1,"indistinguishable")
    return ref["src"]


def audit(report):
    rows = read("/ledger.json")["rows"]
    expected = {s["dst"]:s["src"] for row in rows for s in row["steps"] if s["owner"]=="boundary"}
    links = read("/links.json")["links"]
    check(set(links)==set(expected) and len(links)==5,"scope")
    raw = Path("/target.bit").read_bytes()
    golden = parse(raw,"yadan_monitor")
    transfer = raw.partition(b"\n\n")[2][148:148+624470]
    check(frames(transfer)==golden,"full transfer")
    stats = report["verified"] = Counter()
    # Re-read the graph independently, including the opposite arc.
    candidates = links.keys() | set(expected.values())
    directed = Counter()
    with Path("/full.dmp").open() as f:
        for line in f:
            src,sep,outs = line.partition(":")
            if sep and src in candidates:
                directed.update((src,dst) for dst in outs.split() if dst in candidates)

    def require_arc(src,dst):
        check(directed[src,dst]==1, "unknown physical choice")

    occupied = set()
    for dst,ref in links.items():
        check(ref["positions"]==[p for p,_ in ref["writes"]] and occupied.isdisjoint(ref["positions"]),
              "unowned write")
        occupied.update(ref["positions"])
        require_arc(expected[dst], dst)
        reject("unknown physical choice", require_arc, dst, expected[dst])
        stats["reverse"] += 1
        check(decode(golden,ref)==expected[dst],"different predecessor")
        stats["switches"]+=1
        stats["positions"]+=len(ref["positions"])
        stats["high"]+=sum(v for _,v in ref["writes"])
        for level in (0,1):
            p = next(p for p,v in ref["writes"] if v==level)
            damaged = flip(transfer,p)
            check(changes(damaged,golden)=={p},"unrelated mutation")
            reject("mismatched code",decode,damaged,ref)
            stats["wrong_code"]+=1
        reject("indistinguishable",decode,golden,dict(ref,codes=ref["codes"]+[[v for _,v in ref["writes"]]]))
        stats["extra_source"]+=1
        shifted = dict(ref,positions=[p+1 for p in ref["positions"]])
        reject("mismatched code",decode,golden,shifted)
        stats["wrong_shift"]+=1
        check(decode(golden,ref)==expected[dst],"recovery")
        stats["restored"]+=1
    check(len(occupied)==45,"position count")


if __name__=="__main__":
    result = {}
    try:
        audit(result)
    finally:
        print(json.dumps(result,indent=2))
