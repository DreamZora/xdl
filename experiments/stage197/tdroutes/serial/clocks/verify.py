"""Verify the frozen branch graph without changing the selected routes or codebook."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import json
import tomllib

from analyze import physical_input
from frames import check,parse
from leaves import validate
from pins import at
from readback import reject
from survey import census,kind,target


def selected(links,expected):
    check(links.keys()==expected.keys(), "missing branch")
    for key,source in expected.items():
        check(links[key]["src"]==source, "wrong predecessor")
        if kind(key)=="clk_s":
            check(links[key].get("polarity")=="CLK", "wrong polarity")
    return validate(links)


def match(image,levels):
    check(all(at(image,p)==v for p,v in levels.items()), "wrong clock word")


def faults(links,expected,graph,td):
    results = []
    def mutate(key,reason,replacement):
        broken = deepcopy(links)
        replacement(broken,key)
        results.append(reject(reason,selected,broken,expected))
    scoped = next(key for key in links if kind(key)=="gclk")
    terminal = next(key for key in links if kind(key)=="clk_s")
    shared = next(key for key in links if kind(key)=="hpspx")
    mutate(shared,"missing branch",lambda table,key:table.pop(key))
    mutate(terminal,"wrong polarity",lambda table,key:table[key].update(polarity="INV"))
    mutate(scoped,"wrong predecessor",lambda table,key:table[key].update(src=key))
    mutate(terminal,"ambiguous source",lambda table,key:table[key]["codes"].extend([[0],[1]]))
    src = expected[scoped]
    results.append(reject("parallel or missing", physical_input, terminal, links[terminal]["src"], [terminal]))
    copy = deepcopy(links)
    copy[shared]["positions"] = copy[terminal]["positions"]
    copy[shared]["writes"] = copy[terminal]["writes"]
    copy[shared]["codes"] = copy[terminal]["codes"]
    results.append(reject("repeated bit", selected, copy, expected))
    for altered in (["x999y18_"+src], [graph[scoped][0][:-2]+"0t"], graph[scoped]*2):
        results.append(reject("wrong scoped predecessor",physical_input,scoped,src,altered))
    physical_input(scoped,src,graph[scoped])
    levels = selected(links,expected)
    for p,v in levels.items():
        reject("wrong clock word",match,td,levels|{p:1-v})
    match(td,levels)
    return results


def main(result):
    links = json.loads(Path("/links.json").read_bytes())["links"]
    expected = target()
    selected_values = selected(links,expected)
    _,observed,graph = census(expected)
    classes = Counter()
    for key,row in links.items():
        classes[physical_input(key,row["src"],graph[key])] += 1
        check(observed[key].keys()=={expected[key]}, "historical competitor")
    plan = json.loads(Path("/ledger.json").read_bytes())["rows"]
    other = json.loads(Path("/next-ledger.json").read_bytes())["rows"]
    active = [row for row in plan if row["kind"]=="clock"]
    check(active==[row for row in other if row["kind"]=="clock"], "updated clock requests")
    route_use = Counter(s["dst"] for row in active for s in row["steps"])
    ordinary = tomllib.loads(Path("/ordinary.toml").read_text())
    positions = {w["bit"] for edge in ordinary["switches"] for w in edge["writes"]}
    check(len(positions)==7016 and not positions & selected_values.keys(), "ordinary fields overlap")
    business = {s[end] for row in other if row["kind"]!="clock" for s in row["steps"]
                for end in ("src","dst")}
    check((expected.keys()|set(expected.values())).isdisjoint(business), "ordinary conductor overlap")
    alternatives = Counter(len(set(graph[key]) & business) for key in expected if kind(key)=="clk")
    result.update(target="timing-23", graph=classes, requested=len(active), visits=sum(route_use.values()),
                  distinct=len(route_use), shared=sum(n>1 for n in route_use.values()),
                  fixed=sum(link.get("fixed",False) for link in links.values()),
                  ordinary=dict(bits=len(positions),overlap=0, shared_electrodes=0,
                                possible_other_inputs=alternatives), positions=len(selected_values))
    td = parse(Path("/target.bit").read_bytes(),"yadan_monitor")
    wrong = Counter(kind(key) for key,row in links.items() for p,v in row.get("writes",[]) if at(td,p)!=v)
    result.update(frames=len(td),wrong=wrong)
    match(td,selected_values)
    result.update(rejected=faults(links,expected,graph,td), rejected_levels=len(selected_values),
                  restored=True, timing="not_verified",board="not_run")


if __name__=="__main__":
    report = {}
    try:
        main(report)
    finally:
        print(json.dumps(report,indent=2))
