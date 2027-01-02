"""Control the exact right-edge choices without touching the target monitor."""
from collections import Counter
from pathlib import Path

from frames import check
from trees import edges

KEY = [
    ("x40y13.q0","x40y13.w2beg0"),
    ("x38y13.w2end0","x38y13.n1beg0"),
]
RX = [
    ("x40y35.q1","x40y35.s6beg1"),
    ("x40y29.s6end1","x40y29.e6beg1"),
    ("x35y29.w6end1","x35y29.s2beg1"),
]
KEY_ALT = [
    ("x40y13.q0","x40y13.n2beg0"),
    ("x40y15.n2end0","x40y15.w2beg0"),
    ("x38y15.w2end0","x38y15.s2beg0"),
    ("x38y13.s2end0","x38y13.n1beg0"),
]
RX_START = [
    ("x40y35.q1","x40y35.s2beg1"),
    ("x40y33.s2end1","x40y33.s2beg1"),
    ("x40y31.s2end1","x40y31.w2beg1"),
    ("x38y31.w2end1","x38y31.s2beg1"),
    ("x38y29.s2end1","x38y29.e2beg1"),
    ("x40y29.e2end1","x40y29.e6beg1"),
    RX[-1],
]
RX_TURN = [
    RX[0],
    ("x40y29.s6end1","x40y29.w2beg1"),
    ("x38y29.w2end1","x38y29.w2beg1"),
    ("x36y29.w2end1","x36y29.w2beg1"),
    ("x35y29.w2mid1","x35y29.s2beg1"),
]
REGULAR = [
    ("x36y23.fx4","x36y23.n2beg4"),
    ("x36y25.n2end4","x36y25.local3"),
    ("x36y25.local3","x36y25.clk0"),
]
REGULAR_ALT = [
    ("x36y23.fx4","x36y23.w1beg3"),
    ("x35y23.w1end3","x35y23.n2beg7"),
    ("x35y25.n2end7","x35y25.e2beg7"),
    ("x36y25.e2mid7","x36y25.local5"),
    ("x36y25.local5","x36y25.clk0"),
]
PIN = [("x36y23.f3","x36y23.s2beg3"), ("x36y22.s2mid3","x36y22.e7")]
E7 = {
    "pin_mid":("first",PIN,[
        ("x36y23.f3","x36y23.e1beg2"), ("x37y23.e1end2","x37y23.s1beg1"),
        ("x37y22.s1end1","x37y22.w2beg4"), ("x36y22.w2mid4","x36y22.e7")]),
    "pin_end":("first",PIN,[
        ("x36y23.f3","x36y23.e2beg3"), ("x38y23.e2end3","x38y23.s1beg2"),
        ("x38y22.s1end2","x38y22.w2beg3"), ("x36y22.w2end3","x36y22.e7")]),
}
CASES = {"key":("first",KEY,KEY_ALT), "start":("first",RX,RX_START), "turn":("first",RX,RX_TURN),
         "local":("other",REGULAR,REGULAR_ALT)}


def change(text, segment, route, graph):
    lines = text.splitlines(keepends=True)
    for src,dst in segment:
        line = f"\t\t\t{src},{dst};\n"
        check(lines.count(line)==1, "missing original route")
        i = lines.index(line)
        if dst==segment[0][1]:
            start = i
        lines.remove(line)
    lines[start:start] = [f"\t\t\t{a},{b};\n" for a,b in route]
    after = "".join(lines)
    uses = Counter(dst for _,dst in edges(after))
    nodes = [route[0][0].replace(".","_",1)]+[dst.replace(".","_",1) for src,dst in route]
    for prev,next_node in zip(nodes,nodes[1:]):
        check(uses[next_node.replace("_",".",1)]==1, "conductor busy")
        check([n for n in nodes for dest in graph[n] if dest==next_node]==[prev],"wrong direction")
    return after


def variants(e7=False):
    experiments = E7 if e7 else CASES
    selected = set()
    for _,base,trial in experiments.values():
        for route in base,trial:
            selected.update(dst.replace(".","_",1) for src,dst in route)
            selected.add(route[0][0].replace(".","_",1))
    graph = {}
    with Path("/full.dmp").open() as f:
        for line in f:
            src,_,row = line.partition(":")
            if src in selected:
                graph[src]=row.split()
    for control in (("first",) if e7 else ("first","other")):
        base = Path("/"+control+".pnl").read_text()
        yield control,control,base
        for name,(owner,segment,route) in experiments.items():
            if control==owner:
                yield control,name,change(base,segment,route,graph)
        yield control,control+"_restore",base


def write(report,e7=False):
    count = 0
    for _,name,text in variants(e7):
        with Path("/out",name+".pnl").open("x") as file:
            file.write(text)
        with Path("/out",name+".adc").open("xb") as file:
            file.write(Path("/source.adc").read_bytes())
        count += 1
    report["inputs"]=count
