"""Build a physical pad selection from held-out-independent TD removals."""
import json
from pathlib import Path

from frames import check
from pins import at
from readback import reject

# Each entry lists the source, physical spelling, control and other tested codes.
SOURCE = {
    "a1": ("x39y20_e1beg3", "e1end3", "data_d", ["direct_d_other","different_d_other"]),
    "local5": ("x39y20_e2beg6", "e2mid6", "enable_ce_in", ["direct_ce_in_other"]),
    "ce1": ("x40y20_local5", "local5", "enable_ce", ["data_ce_other"]),
    "local6": ("x39y20_e2beg2", "e2mid2", "direct_sr_in", ["different_sr_in_other"]),
    "sr1": ("x40y20_local6", "local6", "direct_sr", ["data_rst_other","enable_sr_other"]),
}
TILE = "x40y20_"


def resolve(entry, alias, word):
    check(entry["codes"].count(word)==1, "ambiguous word")
    if "parallel" in entry:
        check(entry["parallel"].get(alias) == word, "selected tap")
    else:
        check(entry["alias"] == alias, "unexpected source")
    return entry["src"]


def links(report):
    saved = json.loads(Path("/observed.json").read_bytes())
    points = {name:{int(k):v for k,v in row.items()} for name,row in saved.items()}
    rows = json.loads(Path("/ledger.json").read_bytes())["rows"]
    signals = {s["dst"]:s for row in rows if row["kind"]=="pad" for s in row["steps"] if s["dst"].startswith(TILE)}
    check(signals.keys()=={TILE+key for key in SOURCE},"pad projection")
    pairs = {k:[] for k in SOURCE}
    with Path("/graph").open() as stream:
        for line in stream:
            key,_,tail = line.partition(":")
            if key in {r[0] for r in SOURCE.values()}:
                for dst in tail.split():
                    if dst.startswith(TILE) and dst[len(TILE):] in pairs:
                        pairs[dst[len(TILE):]].append(key)
    groups = report["destinations"] = {}
    report["faults"] = []
    result = {}
    all_points = set()
    check(points["direct_ce"]==points["enable_ce"],"same enable in different layouts")
    for target,(src,alias,first,others) in SOURCE.items():
        dst = TILE+target
        label = TILE+alias
        check(signals[dst]["alias"]==label, "tap identity")
        count = pairs[target].count(src)
        check(count == (2 if alias.startswith("e2mid") else 1), "adjacency count")
        if count==1:
            check(signals[dst]["src"]==src, "actual electrode")
        options = {label:set(points[first])}
        for item in [first]+others:
            check(len(points[item])==2 and all(points[item].values()),"pair encoding")
            if item != first:
                options[item]=set(points[item])
        if count==2:
            changed = points[first.split("_")[0]+"_parallel"]
            check(sorted(changed.values())==[0,1] and
                  {p for p,v in changed.items() if v} < options[label],"parallel delta")
            options[label.replace("e2mid","w2end")] = options[label] ^ changed.keys()
        positions = sorted(set.union(*options.values()))
        check(all_points.isdisjoint(positions), "coincident switches")
        all_points.update(positions)
        words = {k:[int(p in settings) for p in positions] for k,settings in options.items()}
        codes = list(words.values())
        check(len({tuple(c) for c in codes})==len(codes), "duplicated source code")
        entry = result[dst] = dict(src=src,alias=label,positions=positions,codes=codes,
                                   writes=list(zip(positions,words[label])))
        if count==2:
            entry["parallel"]={k:w for k,w in words.items() if k.startswith(TILE)}
            other, = [k for k in entry["parallel"] if k!=label]
            report["faults"].append(reject("selected tap",resolve,entry,label,words[other]))
            check(resolve(entry,other,words[other])==src,"parallel source")
        check(resolve(entry,label,words[label])==src, "selected electrode")
        groups[target] = dict(bits=len(positions), codes=len(codes), edges=count)
    report.update(positions=len(all_points), different=len(result))
    return result


if __name__=="__main__":
    report = {}
    try:
        with Path("/out/selected.json").open("x") as out:
            json.dump(dict(links=links(report)),out)
    finally:
        print(json.dumps(report,indent=2))
