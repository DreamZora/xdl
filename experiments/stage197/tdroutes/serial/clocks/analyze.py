"""Measure disappearance of one declared arc on two other layouts, compare restorations."""
from collections import Counter,defaultdict
import json
from pathlib import Path
import re

from frames import check, parse
from pins import at, changes
from prepare import jobs, remove
from leaves import validate, entry
from survey import census, kind, metadata


def physical(text):
    text = re.sub(r"phyID=\d+", "phyID", text[text.index("Pnl Version:"):])
    return re.sub(r"^\s*(?:MACRO:|INIT_LUT\w+=).+$", lambda m:m[0].upper(), text, flags=re.M)


def measure(label, plan):
    root = Path("/observed",label)
    cmd = Path("/plans",label+".pnl").read_text()
    check(plan==cmd, "request drift")
    check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"]==0, "TD exit")
    log = (root/"td.log").read_text(errors="replace")
    check(not re.search("error:|warning:", log, re.I) and "Build number = 6.2.3.218141" in log
          and 'start command "route' not in log, "tool status")
    check(physical((root/"td/check.pnl").read_text())==physical(plan), "reloaded plan changed")
    return parse((root/"td/design.bit").read_bytes(), "yadan_monitor")


def physical_input(dst,src,row):
    if not row:
        check(kind(dst) in ("vpbxt","vpbxb","gckiob_","hpspx","gclkiob_","hspxr","gckio","vpmxb","vtk"),
              "missing ordinary input")
        return "dedicated"
    if kind(dst) in ("gclk", "iovpbxt"):
        check(re.fullmatch(r"x\d+y18_vpbx3[tb]",src) and row == [src.split("_")[0]+"_"+src],
              "wrong scoped predecessor")
        return "scoped"
    check(row.count(src)==1, "parallel or missing")
    return "direct"


def audit(result):
    source, plans = jobs()
    samples = defaultdict(dict)
    effects = {}
    totals = Counter()
    destinations = Counter()
    for label,(name,edits) in plans.items():
        text = Path("/history",name).read_text()
        base = parse(Path("/controls",name).read_bytes(), "yadan_monitor")
        for job,cuts in edits.items():
            plan = remove(text,source,cuts)
            data = measure(label+"_"+job,plan)
            changed = changes(data,base)
            totals["controls"] += 1
            if not cuts:
                check(not changed, "baseline drift")
                totals[job] += 1
                continue
            if len(cuts)>1:
                check(not changed, "group interaction")
            for dest in cuts:
                values = {p:at(base,p) for p in changed}
                check(samples[dest].setdefault(name,values)==values, "single vs grouped removal")
                check(effects.setdefault(dest,values)==values,"other placement")
    check(len(samples)==81 and all(len(v)==2 for v in samples.values()), "two witnesses")
    layouts, observed, incoming = census(source)
    links = json.loads(Path("/links.json").read_bytes())["links"]
    entry_cal = json.loads(Path("/entry.json").read_bytes())["switches"]
    for dst,row in effects.items():
        check(observed[dst].keys()=={source[dst]}, "competing source")
        totals[physical_input(dst,source[dst],incoming[dst])] += 1
        check(set(incoming[dst]).intersection(source.keys()) <= {source[dst]}, "competing driver")
        if dst in links:
            check(kind(dst)=="clk_s" and not row, "disputed leaf")
            continue
        if not row:
            links[dst] = dict(src=source[dst],fixed=True)
            totals["bound"] += 1
            continue
        if kind(dst) in ("gckiob_","vpmxb"):
            earlier = entry_cal["global_in" if kind(dst)=="gckiob_" else "global_mux"]
            check(dict(earlier)==row,"wrong global entry")
        writes = sorted([p,v] for p,v in row.items())
        active = [v for p,v in writes]
        links[dst] = entry(source[dst], writes, [active,[1-v for v in active]])
        totals["new_codes"] += 1
        destinations[kind(dst)] += len(writes)
    result.update(totals=totals, observed_positions=destinations)
    check(links.keys()==source.keys(), "incomplete clock")
    known = validate(links)
    result.update(entries=len(links), positions=len(known), ones=sum(known.values()))
    with Path("/out/links.json").open("x") as out:
        json.dump(dict(links=links),out)


if __name__ == "__main__":
    result = {}
    try:
        audit(result)
    finally:
        print(json.dumps(result,indent=2))
