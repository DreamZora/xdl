"""Independent reader for the active branches of a single programmed graph."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import re
import sys
import tomllib

from frames import check, parse
from pins import at, changes
from projection import frames
from readback import reject


GRAPH = tomllib.loads(Path("/device.toml").read_text())
LINKS = json.loads(Path("/links.json").read_bytes())["links"]
WIRES = {site["pins"]["p"]:site["name"] for site in GRAPH["sites"]}
EDGES = {edge["to"]:edge for edge in GRAPH["switches"]}


def cases():
    inventory = json.loads(Path("/ledger.json").read_bytes())
    rows = [row for row in inventory["rows"] if row["kind"]=="clock"]
    seen = Counter(s["dst"] for row in rows for s in row["steps"])
    check(len(rows)==47 and len(seen)==112, "clock scope")
    options = {}
    for key,n in (("shared",2),("last",1)):
        path = min([s["dst"] for s in row["steps"]] for row in rows if row["sink"].endswith(
            ("clk_s0","clk_s1","clk_s2","clk_s3")) and seen[row["steps"][1]["dst"]]==n
            and seen[row["steps"][2]["dst"]]>n)
        options[key] = path
    shared = options["shared"]
    fixed = next(s for s in shared if LINKS[s].get("fixed") and seen[s]>1)
    return options, dict(leaf_cut=shared[0],tap_cut=shared[1],fixed_cut=fixed)


def prepare():
    model = Path("/base.xum").read_text()
    pins = json.loads(Path("/base.json").read_text())
    options, blocked = cases()
    for case, path in options.items():
        removed = WIRES[path[0]]
        board = deepcopy(pins)
        check(board["pins"].pop(removed)==removed, "terminal pad")
        edited, n = re.subn("^    out "+removed+": bit,?\n", "", model, flags=re.M)
        edited = edited.replace(",\n) {","\n) {")
        edited, m = re.subn("^    drive "+removed+r" = src\d+\n","",edited,flags=re.M)
        check(n==m==1 and len(board["pins"])==462,"one fewer terminal")
        with Path("/inputs",case+".xum").open("x") as f:
            f.write(edited)
        with Path("/inputs",case+".json").open("x") as f:
            json.dump(board,f)
    for case,node in blocked.items():
        with Path("/inputs",case+".json").open("x") as f:
            json.dump(dict(pins,disabled_switches=[EDGES[node]["name"]]),f)
    print(json.dumps(dict(cuts=list(blocked),withdrawals=list(options))))


def delivery(root):
    info,layout,circuit=[json.loads((root/file).read_bytes())
                         for file in ("report.json","layout.json","circuit.json")]
    check(info["implementation"]=="native" and info["timing"]=="not_verified"
          and info["board"]=="not_run","native status")
    table = info["device_bindings"]
    wires = table["wires"]
    mapping = {}
    sinks = {}
    for cell,index in zip(circuit["cells"],layout["sites"],strict=True):
        owner = table["sites"][index]
        wire = owner["pins"]["p"]
        check(cell["name"]==owner["name"]==WIRES[wire] and not owner["writes"], "site identity")
        if cell["kind"]=="input":
            mapping[str(cell["outputs"]["O"])] = wire
        else:
            check(cell["kind"]=="output" and wire not in sinks, "output binding")
            sinks[wire] = str(cell["inputs"]["I"])
    bound = {(s["from"],s["index"]):s for s in table["switches"]}
    selected, values = {}, {}
    for net, route in layout["routes"].items():
        for hop in route:
            edge = bound[tuple(hop)]
            src,dst = wires[edge["from"]], wires[edge["to"]]
            expected = EDGES[dst]
            check(expected["from"]==src and expected["writes"]==edge["writes"]
                  and not edge["invert"] and dst not in selected, "edge changed")
            if dst in LINKS:
                ref = LINKS[dst]
                check(ref["src"]==src and dict(ref.get("writes",()))==
                      {w["bit"]:w["value"] for w in edge["writes"]}, "clock selection")
            selected[dst] = src, mapping[net]
            for w in edge["writes"]:
                check(w["bit"] not in values, "duplicate physical setting")
                values[w["bit"]] = w["value"]
    paths = {}
    for sink,net in sinks.items():
        path = []
        point = sink
        while point != mapping[net]:
            check(point in selected and point not in path and selected[point][1]==mapping[net], "not connected")
            path.append(point)
            point = selected[point][0]
        paths[sink] = (point,path)
    check(len(mapping)==99 and len(selected)==info["switches"]
          and selected.keys()=={node for _,trail in paths.values() for node in trail}, "inactive segment")
    raw = (root/"image.bit").read_bytes()
    image = frames(raw)
    check(all(at(image,p)==v for p,v in values.items()) and sum(int.from_bytes(row,"big").bit_count()
          for row in image)==sum(values.values()),"unexpected configuration")
    return paths,selected,values,raw,image


def preserved(expected,actual):
    check(actual==expected, "retained branch moved")


def audit(report):
    options, blocked = cases()
    ref = parse(Path("/serial.bit").read_bytes(),"yadan_monitor")
    paths,used,fields,raw,before = delivery(Path("/base"))
    check(len(fields)==8140 and used.keys()==EDGES.keys() and len(paths)==364, "joint scope")
    check(all(at(ref,p)==v for p,v in fields.items()),"reference disagreement")
    report.update(revision=Path("/revision.txt").read_text().strip(), base=dict(terminals=len(paths),
                  edges=len(used),positions=len(fields)), changes={}, rejected=[], board="not_run",
                  timing="not_verified")
    for case,path in options.items():
        active,edges,values,binary,image = delivery(Path("/",case,"delivery"))
        preserved({k:v for k,v in paths.items() if k!=path[0]},active)
        remove = set(path[:1 if case=="shared" else 2])
        check(used.keys()-edges.keys()==remove and edges.items() <= used.items(), "other segment dropped")
        omitted = {w["bit"]:w["value"] for node in remove for w in EDGES[node]["writes"]}
        check(values.items() <= fields.items() and fields.keys()-values.keys()==omitted.keys(), "discarded positions")
        changed = changes(before,image)
        check(changed=={p for p,v in omitted.items() if v}, "unrelated change")
        check((binary==raw)==(case=="shared"), "unchanged zero")
        report["changes"][case] = dict(terminal_count=len(active), active_clock_edges=len(edges.keys() & LINKS.keys()),
            retained=len(values), withdrawn=len(omitted), deleted_switches=len(remove), changed=len(changed),
            unaffected_nets=len({src for src,_ in active.values()})-1)
        broken = deepcopy(active)
        sink = next(k for k,(_,trail) in active.items() if path[2] in trail)
        broken[sink][1].remove(path[2])
        report["rejected"].append(reject("retained branch moved", preserved, active, broken))
    for case in blocked:
        root = Path("/"+case)
        check(not (root/"delivery").exists() and "E_IMPLEMENT" in (root/"implement.log").read_text(), "missing rejection")
        report["rejected"].append(case)
    check(delivery(Path("/restore/delivery"))==(paths,used,fields,raw,before), "restore")
    report["restored"] = True


if __name__=="__main__":
    if sys.argv[1]=="prepare":
        prepare()
    else:
        result = {}
        try:
            audit(result)
        finally:
            print(json.dumps(result,indent=2))
