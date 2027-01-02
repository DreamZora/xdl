"""Recover each two-hop path using the physical graph, not a chosen layout."""
from collections import defaultdict
from pathlib import Path
import json
import sys
import tomllib

import alias
import conductors
from fanout import flip
from frames import check, parse
import gaps
import learn
import logic
from model import toml
from pins import at, changes
from projection import frames
from readback import reject
from tiles import split
from witness import resolves


def physical():
    profiles, locate = gaps.install()
    learn.extend(profiles)
    proofs = json.loads(Path("/proof.json").read_bytes())
    check(len(proofs) == 4, "unresolved conductor")
    text = Path("/divider.pnl").read_text()
    nets = list(alias.wires(text))
    incoming = defaultdict(list)
    nodes = set()
    wanted = {w for net in nets for w in net}
    with Path("/full.dmp").open() as f:
        for line in f:
            src, sep, rest = line.partition(":")
            if sep and src.startswith("x"):
                nodes.add(src)
                for dst in rest.split():
                    if dst in wanted:
                        incoming[dst].append(src)
    check(len(nodes) == 649774, "incomplete graph")
    routes = []
    occupied = set()
    for target, proof in sorted(proofs.items()):
        net, = [net for net in nets if target in net]
        pin, = [v for v in net if "_slice[" in v and ".clk" not in v
                and target in incoming[net[v]]]
        sink = net[pin]
        start = proof["physical"]
        segment = []
        for src, end in ((start, target), (target, sink)):
            possible = conductors.possible(net[end], net, nodes, incoming[end])
            check(possible == [src], "missing, ambiguous or repeated physical edge")
            x,y,name = split(end)
            key = alias.relative(net[end], x, y)
            codes = profiles[name]
            observed = codes[key]
            if end == target:
                check(resolves(proof, end, src, codes, observed, incoming[end]), "conductor identity")
            else:
                check(sum(row == observed for row in codes.values()) == 1, "uncertain terminal selection")
            base = locate(f"x{x}y{y}z0")[0]
            field = {base+p:v for p,v in observed.items()}
            check(occupied.isdisjoint(field) and any(field.values()), "selector overlap or all zero")
            occupied.update(field)
            segment.append((src, end, field))
        routes.append(segment)
    return routes, profiles, locate, incoming, proofs


def prepare(routes, output):
    previous = tomllib.loads(Path("/before/device.toml").read_text())
    graph = dict(schema=2, part="local_alias", package="terminals", revision="checked-1", requires=["routing","frames"],
                 bits=previous["bits"], recipe=previous["recipe"], sites=[], resources=[], wires=[], switches=[],
                 modes={k:previous["modes"][k] for k in ("entry","exit")})
    board = dict(part=graph["part"], package=graph["package"], pins={})
    open_rows = []
    for i, segment in enumerate(routes):
        for j, (src,dst,field) in enumerate(segment):
            name = f"link{i}_{j}"
            graph["switches"].append(dict(name=name, to=dst, writes=[
                dict(bit=p,value=bool(v)) for p,v in sorted(field.items())], **{"from":src}))
            if j == 0:
                open_rows.append(name)
                graph["wires"].append(src)
            graph["wires"].append(dst)
        for label, mode, terminal in (("sample","entry",segment[0][0]), ("seen","exit",segment[1][1])):
            name = label+str(i)
            x,y,_ = split(terminal)
            graph["sites"].append(dict(name=name, mode=mode, resources=[name], x=x, y=y,
                                       pins=dict(p=terminal), pad=name))
            board["pins"][f"{label}[{i}]"] = name
            graph["resources"].append(name)
    with Path("/out/pins.json").open("x") as out:
        json.dump(board, out)
    for i,name in enumerate(open_rows):
        with Path(f"/out/open{i}.json").open("x") as out:
            json.dump(dict(board, disabled_switches=[name]),out)
    for key in ("device","conflict"):
        if key == "conflict":
            other = graph["switches"][0]["writes"][0]
            graph["switches"][-1]["writes"].append(dict(bit=other["bit"],value=not other["value"]))
        with Path("/out", key+".toml").open("x") as out:
            for label, value in graph.items():
                print(label+"="+toml(value),file=out)
    output.update(edges=len(graph["switches"]), endpoints=len(routes),
                  fields=sum(len(field) for route in routes for _,_,field in route))


def compare(context, output):
    routes, profiles, locate, incoming, proofs = context

    def decode(frame):
        used = {}
        for row in routes:
            for src,dst,_ in row:
                x,y,name = split(dst)
                codes = profiles[name]
                base = locate(f"x{x}y{y}z0")[0]
                values = {p:at(frame, base+p) for p in next(iter(codes.values()))}
                options = [k for k, bits in codes.items() if bits == values]
                if dst in proofs:
                    check(resolves(proofs[dst], dst, src, codes, values, incoming[dst]), "wrong alias")
                else:
                    check(len(options) == 1, "wrong endpoint")
                used.update({p+base:v for p,v in values.items()})
        check(used == {p:v for row in routes for _,_,field in row for p,v in field.items()},
              "decoded path")
        return used

    output.update(revision=json.loads(Path("/runs/status.json").read_bytes())["revision"],
                  board="not_run", timing="not_checked", runs={})
    blank = [bytes(488)]*1259
    for label in ("base","restore"):
        root = Path("/runs", label, "delivery")
        raw = (root/"image.bit").read_bytes()
        data = frames(raw)
        used = decode(data)
        check(changes(data, blank) == {p for p,v in used.items() if v}, "unexpected write")
        pairs, _, receipt = logic.read(root)
        table = receipt["device_bindings"]
        layout = json.loads((root/"layout.json").read_bytes())
        switches = {(s["from"],s["index"]):(table["wires"][s["from"]],table["wires"][s["to"]])
                    for s in table["switches"] if not s["invert"]}
        check(len(switches) == 8, "unexpected candidate count")
        for i, row in enumerate(routes):
            driver = pairs["sample"+str(i)][0]
            sink = pairs["seen"+str(i)][0]
            net = driver["outputs"]["O"]
            check(sink["inputs"]["I"] == net and driver["name"] == f"sample[{i}]" and
                  sink["name"] == f"seen[{i}]", "wrong route endpoints")
            check([switches[tuple(hop)] for hop in layout["routes"][str(net)]] ==
                  [(src,dst) for src,dst,_ in row], "physical route")
        expected = [[i >> n & 1 for n in range(4)] for i in range(16)]
        for case, wanted in enumerate(expected):
            levels = {row[0][0]:case>>i & 1 for i,row in enumerate(routes)}
            for row in routes:
                for src,dst,field in row:
                    check(all(at(data, p) == v for p,v in field.items()), "unpowered edge")
                    levels[dst] = levels[src]
            check([levels[row[-1][1]] for row in routes] == wanted, "observed values")
        output["runs"][label] = dict(states=len(expected), bits=len(used), ones=sum(used.values()), frames=len(data))
        if label == "base":
            initial, reference = raw, used
            output["faults"] = [reject("wrong alias", decode, flip(raw, min(row[0][2]))) for row in routes]
        else:
            check(initial == raw, "restore")
    vendor = output["vendor"] = {}
    for label in ("base", "south6", "south2", "north", "return", "both", "restore"):
        folder = Path("/reload", "td-"+label, "design")
        actual = parse((folder/"td/design.bit").read_bytes(), "yadan_blink")
        check(decode(actual) == reference, "driver or selector mismatch")
        vendor[label] = dict(absolute=len(reference), wrong=0)


if __name__ == "__main__":
    report = {}
    try:
        context = physical()
        if sys.argv[1] == "prepare":
            prepare(context[0], report)
        else:
            compare(context, report)
    finally:
        print(json.dumps(report, indent=2))
