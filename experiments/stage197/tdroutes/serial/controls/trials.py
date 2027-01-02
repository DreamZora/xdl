"""Independent midpoint spellings and foldback routes in other serial placements."""
from collections import Counter
import json
from pathlib import Path

from detours import emit, path
from frames import check
from inspect_routes import nets
from tiles import split


def graph():
    result = {}
    with Path("/full.dmp").open() as stream:
        for line in stream:
            src, _, tail = line.partition(":")
            if src.startswith("x"):
                x, y, name = split(src)
                if 32 < x <= 40 and 14 <= y <= 24:
                    result[src] = [n for n, count in Counter(tail.split()).items() if count == 1]
    return result


def bend(text, packets, row):
    network = next(name for name, edges in packets.items()
                   if ("x39y20_w6end2","x39y20_e2beg2") in edges)
    before = packets[network]
    start = before.index(("x36y20_n6end2","x36y20_e6beg2"))
    finish = before.index(("x39y20_w6end2","x39y20_e2beg2"))
    used = {dst for routes in packets.values() for _,dst in routes}
    current = graph()
    root = "x36y14_n6beg2"
    entry = f"x36y{row}_e6beg2"
    back = f"x39y{row}_e2beg2"
    return_wire = f"x40y{row}_w2beg2"
    check(not {entry,back,return_wire} & used, "foldback conflict")
    if row == 17:
        check(entry in current[root], "no midpoint")
        prefix = [(f"x36y{row}_n6mid2",entry)]
    else:
        first = "x36y17_w2beg2"
        check(first in current[root] and first not in used, "prefix")
        path_to_entry = path(current, first, {entry}, used|{back,return_wire,first}, 6)
        check(path_to_entry, "no prefix")
        prefix = [("x36y17_n6mid2",first),*path_to_entry]
    check(back in current[entry] and return_wire in current[back], "no turn")
    middle = [(f"x39y{row}_w6end2",back),(f"x40y{row}_e2mid2",return_wire)]
    goal = before[finish][1]
    suffix = path(current,return_wire,{goal},used|{b for _,b in prefix+middle},7)
    check(suffix and not any(b.startswith("x40") for _,b in suffix), "no return")
    trial = [*before[:start], *prefix, *middle, *suffix, *before[start+1:finish], *before[finish+1:]]
    check(len({b for _,b in trial})==len(trial), "destination conflict")
    return network, trial, back


def midpoint(text, packets):
    found = [(name,i) for name,edges in packets.items() for i,(src,dst) in enumerate(edges)
             if src.endswith("_e2end4") and dst.endswith("_ce3")]
    (network,i), = found
    trial = list(packets[network])
    src,dst = trial[i]
    x,y,_ = split(src)
    check(any(b==f"x{x-2}y{y}_e2beg4" for _,b in trial), "missing controller")
    trial[i] = f"x{x-1}y{y}_e2mid4",dst
    return network, trial,dst


def prepare():
    pins = Path("/pins").read_text()
    check("LOCATION=P34" in pins and "LOCATION=P52" in pins, "serial pins")
    tests = {}
    for i,seed in enumerate(("default-7","area-4","runtime-16","timing-6")):
        name = "yadan_monitor/"+seed
        text = Path("/plans",name).read_text()
        packets = dict(nets(text))
        cases = [("tap"+str(i),midpoint(text, packets))] if i<3 else [
            ("bend"+str(r),bend(text,packets,r)) for r in (17,18)]
        restore = "restore"+str(i)
        for label,(net,trial,dst) in cases:
            emit(text,pins,net,trial,label)
            tests[label] = [name,net,dst,restore]
        emit(text,pins,net,packets[net],restore)
    with Path("/out/checks.json").open("x") as out:
        json.dump(tests,out)
    print(json.dumps(dict(planned=len(tests),originals=4)))


if __name__=="__main__":
    prepare()
