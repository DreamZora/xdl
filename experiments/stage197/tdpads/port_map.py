"""Prepare both matched routes for each P23 sink without mapping a single-hop mux by inference."""
import json
from pathlib import Path
import tomllib

from frames import check
from branches import line, modify, save, shift
from selection import declaration
from trees import connect, endpoints, track

GROUPS = ("d", "ce", "rst", "clk")
POWER = {"d": 10, "ce": 12, "rst": 4, "clk": 7}
TRUNK = ("release", "x15y8_w6beg3", "x9y8_s6beg3", "x9y2_w6beg3", "x3y2_w6beg3")
# Core rail, new pad routes, expected change from the baseline.
SAMPLES = {
    "base": (3, (), 0),
    "d": (3, ("d",), 10),
    "ce": (3, ("ce",), 12),
    "rst": (3, ("rst",), 4),
    "clk": (3, ("clk",), 12),
    "data": (3, GROUPS[:3], 26),
    "mixed": (3, GROUPS, 38),
    "all": (0, (), 47),
    "zero": (0, ("clk",), 49),
    "together": (0, GROUPS, 75),
    "restore": (3, (), 0),
}


def load_codes():
    raw = json.loads(Path("/codes.json").read_bytes())
    check({key:len(row) for key,row in raw.items()} == POWER | {"entry":9}, "field inventory")
    return {k:{int(p):v for p,v in row.items()} for k,row in raw.items()}


def save_json(name, value):
    with Path("/out",name+".json").open("x") as stream:
        json.dump(value,stream)


def graph():
    from measured import conductors, END, PINS, SOURCE

    table = tomllib.loads(Path("/before/device.toml").read_text())
    codes = load_codes()
    original = set(table["modes"]["ten"]["nodes"][0]["offsets"])
    original.update(w["bit"] for s in table["sites"]+table["switches"] for w in s.get("writes", []))
    added = set().union(*codes.values())
    check(len(original) == 3165 and len(added) == 42 and original.isdisjoint(added), "new field collision")
    for src, dst in zip(TRUNK, TRUNK[1:]):
        check(sum((s["from"],s["to"]) == (src,dst) for s in table["switches"]) == 1, "missing reset")
    pad, = [s for s in table["sites"] if s["name"] == "P23"]
    check(pad["pins"] == dict(pulse="spine3", data="pad_next", clear="release", gate="tick", stored="led"),
          "previous pad binding")
    before = set(table["wires"])
    edges = []
    nodes = set()

    def add(src, dst, name, values):
        check(src in nodes or src in before, "unbound driver")
        check(dst not in before, "old wire collision")
        nodes.add(dst)
        edges.append({"from":src, "to":dst, "name":name,
                      "writes":[dict(bit=p,value=bool(v)) for p,v in values.items()]})

    for key in GROUPS:
        pad["pins"][PINS[key]] = END[key]
        if key == "rst":
            add(TRUNK[-1], "x2y2_s2beg3", "p23_reset_entry", codes["entry"])
        for choice in (0,1):
            path = conductors(key,choice)
            if key == "clk":
                path[0] = "spine0" if choice else "spine3"
            elif key == "rst":
                path = path[1:]
                check(path[0] == "x2y2_s2beg3", "wrong reset branch")
            else:
                path[0] = SOURCE[key]
            # Several physical hops respond together. Only the complete
            # selected path owns these bits, not any one of its hops.
            conditions = {p:v^choice for p,v in codes[key].items()}
            for i, (src,dst) in enumerate(zip(path,path[1:])):
                add(src,dst,f"p23_{key}_{choice}_{i}",conditions)

    check(len(edges) == 25, "physical hop count")
    table["switches"] += edges
    table["wires"] += sorted(nodes)
    table["revision"] = "pad-inputs-1"
    with Path("/out/device.toml").open("x") as dst:
        dst.write(declaration(table))
    for name, (rail, changed, _) in SAMPLES.items():
        base = "all" if not rail else "restore" if name == "restore" else "base"
        board = json.loads(Path("/before",base+".json").read_bytes())
        board["disabled_switches"] += [f"p23_{k}_{int(k not in changed)}_0" for k in GROUPS]
        save_json(name,board)
        if name == "base":
            for k in GROUPS:
                save_json("cut_"+k,dict(board,disabled_switches=board["disabled_switches"]+[f"p23_{k}_0_0"]))
    site = next(s for s in table["sites"] if s["name"] == "P23")
    field = site["writes"][0]
    for edge in edges:
        if edge["to"] == END["ce"]:
            edge["writes"].append(dict(bit=field["bit"], value=not field["value"]))
    with Path("/out/conflict.toml").open("x") as dst:
        dst.write(declaration(table))
    return dict(hops=len(edges), wires=len(nodes), original=len(original), added=len(added), cases=len(SAMPLES))


def pad_only(text):
    # The 3-rail path has no other remaining users. Remove its two trunk
    # edges as well as the pad leaf before extending the existing 0 tree.
    target = "x1y0.pad[3].osclk"
    rows, terms, _ = endpoints(text,True)
    prior = connect(rows,terms)
    check(len(prior)==15 and all(track(p)==("3" if t == target else "0") for t,p in prior.items()),
          "clock consumers")
    for src,dst in zip(("x16y36.vtk25", *prior[target]),prior[target]):
        if dst in ("x16y18.hpspx3","x16y18.hspx3l","x5y18.vpbx3b","x5y0.gclk3","x5y0.iogclk3",
                   "x1y0.osclkswi3",target):
            pair = line(src+","+dst)
            check(text.count(pair)==1,"old clock branch")
            text = text.replace(pair,"")
    entry = line("x16y18.hpspx0,x16y18.hspx0l")
    check(text.count(entry)==1,"clock fanout")
    values = ["x16y18.hspx0l", "x5y18.vpbx0b", "x5y0.gclk0", "x5y0.iogclk0", "x1y0.osclkswi3", target]
    return text.replace(entry,entry+"".join(line(a+","+b) for a,b in zip(values,values[1:])))


def controls():
    from measured import identity

    results = json.loads(Path("/status.json").read_bytes())
    check(SAMPLES.keys() <= results.keys() and all(s == "delivered" for key,s in results.items()
              if key in SAMPLES), "missing production")
    for name, (rail, selected, _) in SAMPLES.items():
        plan = Path("/cores" if rail == 0 else "/original").read_text()
        for key in selected:
            if key == "clk":
                plan = pad_only(plan) if rail == 0 else shift(plan)
            else:
                plan = modify(plan,key)
        for key in GROUPS:
            identity(plan,key,key in selected)
        rows, terms, _ = endpoints(plan,True)
        paths = connect(rows,terms)
        check(len(paths) == 15 and all(track(p)==str(rail) for t,p in paths.items() if ".pad[" not in t),
              "changed core users")
        save(name,plan)
    return dict(controls=len(SAMPLES))


if __name__ == "__main__":
    import sys
    print(json.dumps(graph() if sys.argv[1] == "prepare" else controls(),indent=2))
