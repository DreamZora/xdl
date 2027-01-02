"""Use complete observed route deltas. Configuration fields do not imply a per-hop switch code."""
from collections import defaultdict
from pathlib import Path
import json
import re
import tomllib

from branches import ORIGINAL, ALTERNATE, line, modify, shift
from frames import check, parse
from pads import load
from pins import at, changes
from trees import connect, endpoints, track
from readback import reject


START = dict(d="x2y1_f4", ce="x2y2_f7", rst="x3y2_w6beg3")
END = dict(d="x2y0_a0", ce="x2y0_ce0", rst="x2y0_sr0", clk="x1y0_osclkswi3")
TERMINAL = dict(d="do[0]", ce="ce", rst="rst", clk="osclk")
PINS = dict(d="data", ce="gate", rst="clear", clk="pulse")
SOURCE = dict(d="pad_next", ce="tick", rst="x3y2_w6beg3")
DUMP = Path("/graph")


def clock(rail):
    return [f"x16y18_x16y18_hspx{rail}l", f"x5y18_x5y18_vpbx{rail}b",
            f"x5y0_gclk{rail}", f"x5y0_iogclk{rail}", END["clk"]]


def conductors(key, other):
    if key == "clk":
        return clock(0 if other else 3)
    return [START[key]] + [part.split(",")[1].replace(".", "_") for part in (ALTERNATE if other else ORIGINAL)[key]]


def checked(graph, route):
    for a, b in zip(route, route[1:]):
        check(graph[a].count(b) == 1, "not a single directed hop")


def topology(report):
    blocks = [conductors(key, other) for key in END for other in (False, True)]
    nodes = set().union(*blocks)
    graph = {}
    with DUMP.open() as stream:
        for row in stream:
            name, _, values = row.partition(":")
            if name in nodes:
                check(name not in graph, "duplicate object")
                graph[name] = values.split()
    check(graph.keys() == nodes, "missing conductor")
    for route in blocks:
        checked(graph, route)
    bad = list(blocks[0])
    bad.reverse()
    faults = [reject("not a single directed hop", checked, graph, bad)]
    source = blocks[0][0]
    duplicate = {source: graph[source]+graph[source]}
    faults.append(reject("not a single directed hop", checked, duplicate, blocks[0]))
    checked(graph, blocks[0])
    report.update(nodes=len(nodes), edges=len({pair for r in blocks for pair in zip(r,r[1:])}),
                  rejected=faults)
    return graph


def identity(text, key, other):
    rows, terms, nets = endpoints(text, True)
    target = f"x1y0.pad[3].{TERMINAL[key]}"
    tail = line(END[key].replace("_", ".")+","+target)
    blocks = [v for v in nets.values() if tail in v]
    check(len(blocks) == 1, "wrong pad sink")
    if key == "clk":
        path = connect(rows, terms)
        check(track(path[target]) == ("0" if other else "3"), "pad rail")
        return
    block, = blocks
    chain = ALTERNATE if other else ORIGINAL
    for item in chain[key]:
        check(block.count(line(item)) == 1, "no route on target net")
    if key == "rst":
        check(block.count(line("x3y2.w6end3,x3y2.w6beg3")) == 1, "reset root")


def verified(sample, text):
    root = Path("/samples", sample)
    return load(root, text, ())


def training(report):
    from predict import predictor
    import check as known
    topology(report)
    table = tomllib.loads(Path("/before/device.toml").read_text())
    offsets = set(table["modes"]["ten"]["nodes"][0]["offsets"])
    protected = offsets | {w["bit"] for s in table["sites"]+table["switches"] for w in s.get("writes", [])}
    report.update(protected=len(protected), cases={}, overlap={})
    rails = {s["name"]:{w["bit"] for w in s["writes"]} for s in table["switches"]
             if s["name"] in ("spine3","spine0")}
    check(len(rails["spine3"]) == len(rails["spine0"]) == 5, "spine fields")
    data = {}
    for key in END:
        which = key if key != "clk" else "d"
        plan = Path("/"+which+".pnl").read_text()
        plan = re.sub(r"^(\t+MACRO:)([^\n]+)$",lambda m: m[1]+m[2].upper(),plan,flags=re.M)
        plan = plan.replace("16'h","16'H")
        alternate = shift(plan) if key == "clk" else modify(plan,key)
        identity(plan,key,False)
        identity(alternate,key,True)
        first = verified(which+"_base", plan)
        check(first == parse(Path("/"+which+".bit").read_bytes(), "hand_blink"), "original output mismatch")
        other = verified(key+"_other", alternate)
        difference = changes(first,other)
        held = protected & difference
        if key == "clk":
            check(held == rails["spine0"], "shared clock")
            difference -= held
        check(difference.isdisjoint(protected), "field overlap")
        data[key] = {addr:at(first,addr) for addr in sorted(difference)}
        info = report["cases"][key] = dict(original=len(conductors(key,False))-1,
            other=len(conductors(key,True))-1, distinct=len(difference), common=len(held),
            ones=sum(data[key].values()))
        for preceding, previous in data.items():
            if key != preceding and not difference.isdisjoint(previous):
                report["overlap"][preceding+"/"+key] = len(difference & previous.keys())
        check(0 < info["ones"] < len(difference), "unusable selector")
    # The common reset segment is unchanged in both controls; use the
    # existing logic-grid codebook and verify its exact source independently.
    locate = predictor(known.pads(Path("/package/td.log").read_text(errors="replace")))
    profiles = json.loads(Path("/profiles.json").read_bytes())
    anchor = locate("x2y2z0")[0]
    codes = defaultdict(dict)
    for name, offset, choices in profiles:
        if name == "s2beg3":
            for source, level in choices:
                codes[tuple(source)][anchor+offset] = level
    common = codes[0,0,"e6end3"]
    check(any(common.values()) and list(codes.values()).count(common) == 1, "ambiguous reset entry")
    check(set(common).isdisjoint(protected) and all(set(common).isdisjoint(items) for items in data.values()),
          "shared reset collision")
    check(not report["overlap"], "overlapping responses")
    for case in ("rst_base", "rst_other"):
        raw = parse(Path("/samples",case,"td/design.bit").read_bytes(),"hand_blink")
        check(all(at(raw,p)==v for p,v in common.items()), "shared reset field")
    data["entry"] = common
    report["entry"] = len(common)
    with Path("/out/codes.json").open("x") as stream:
        json.dump(data,stream)


if __name__ == "__main__":
    result = {}
    try:
        training(result)
    finally:
        print(json.dumps(result, indent=2))
