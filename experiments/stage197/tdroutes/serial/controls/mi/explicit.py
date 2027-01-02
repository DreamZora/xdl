"""An explicit constant table at an unused site, routed into the original MI receiver."""
from collections import defaultdict
import json
from pathlib import Path
import tomllib

from fit import bits, fields, geometry
from frames import check
import gaps
from project import graph, predecessor
from tiles import split

SITE = "x35y25z0"
OUTPUT = "x35y25_f1"
PIVOT = "x35y25_s2beg1"
SINK = "x35y23_mi2"
WIRE = "x35y23_s2end1"


def variant(text, value):
    check("location x35y25_0;" not in text and "x35y25_0(" not in text and
          "x35y25.slice[0]" not in text and "x35y23.slice[1].mi[0]" not in text,
          "occupied site")
    check("serial_explicit" not in text and
          "elapsed_reg[7]_syn_4, q[0], [35,23] ;" in text, "original primed driver")
    start = text.index("\n\tnet ")
    end = text.rindex("\n}")
    check("phyID=113" not in text, "used identity")
    block = """
\tinstance serial_explicit
\t{
\t\tmodel mslice;
\t\tproperty
\t\t{
\t\t}
\t\tattribute
\t\t{
\t\t\tINIT_LUT1=16'bVALUE
\t\t\tMODE:LOGIC
\t\t}
\t\tport
\t\t{
\t\t}
\t\tprimitive
\t\t{
\t\t}
\t\tlocation x35y25_0;
\t}""".replace("VALUE", str(value)*16)
    branch = """
\tnet serial_explicit_q
\t{
\t\tpin
\t\t{
\t\t\telapsed_reg[7]_syn_4, mi[0], [35,23] ;
\t\t\tserial_explicit, f[1], [35,25] ;
\t\t}
\t\tphysical_id
\t\t{
\t\t\tphyID=113
\t\t}
\t\troute
\t\t{
\t\t\tx35y25.slice[0].f[1],x35y25.f1;
\t\t\tx35y25.f1,x35y25.s2beg1;
\t\t\tx35y23.s2end1,x35y23.mi2;
\t\t\tx35y23.mi2,x35y23.slice[1].mi[0];
\t\t}
\t}"""
    return text[:start]+block+text[start:end]+branch+text[end:]


def selector(dst, src, alias, grid, blocks, order, history, images):
    x,y,name = split(dst)
    inputs = defaultdict(list)
    for k,i,_,node,_ in history["rows"][name]:
        inputs[tuple(k)].append((i,split(node)[:2]))
    added = fields(grid,blocks,order,inputs,images,162)
    offsets = sorted(set(history["positions"][name])|added.keys())
    candidates = {}
    observed = set()
    for k,rows in inputs.items():
        launch = predecessor(dst,k)
        for i,xy in rows:
            code = bits(images[i],grid[xy],offsets)
            check(candidates.setdefault(launch,code)==code, "conflicting predecessor")
            if launch==src and xy!=(x,y):
                observed.add(xy)
    check(len(observed)>=3, "offsite count")
    code = candidates[src]
    check(sum(c==code for c in candidates.values())==1 and sum(code)>0,"ambiguous launch")
    positions = [grid[x,y]+d for d in offsets]
    return dict(src=src, alias=alias, writes=list(zip(positions,code,strict=True)),
                positions=positions,codes=list(candidates.values()))


def prepare():
    data = tomllib.loads(Path("/device.toml").read_text())
    text = Path("/original.pnl").read_text()
    check({OUTPUT,PIVOT,SINK}.isdisjoint(data["wires"]),"used wire")
    arcs = graph({PIVOT,SINK})
    check(arcs[PIVOT].count(OUTPUT)==arcs[SINK].count(PIVOT)==1,"directed arcs")
    profiles, locate = gaps.install()
    history = json.loads(Path("/history.json").read_text())
    check(len(history["cases"])==233 and "yadan_monitor/timing-23" not in history["cases"],"target leak")
    archive = [Path("/images",str(i)).read_bytes() for i in range(233)]
    grid, blocks, order = geometry(locate,profiles)
    links = {dst:selector(dst,src,alias,grid,blocks,order,history,archive)
             for dst,src,alias in ((PIVOT,OUTPUT,OUTPUT),(SINK,PIVOT,WIRE))}
    rows = json.loads(Path("/fields.json").read_text())["z0_F1"]
    delta = locate(SITE)[0]-locate("x1y56z0")[0]
    positions = [p+delta for p in rows]
    original = {w["bit"] for group in ("sites","switches") for elem in data[group] for w in elem.get("writes",[])}
    reserved = positions + [p for link in links.values() for p in link["positions"]]
    check(len(set(reserved))==len(reserved) and original.isdisjoint(reserved), "configuration overlap")
    for label,value in (("one",1),("zero",0)):
        with Path("/out",label+".pnl").open("x") as f:
            f.write(variant(text,value))
        with Path("/out",label+".json").open("x") as f:
            constant = dict(root=OUTPUT,sink=SINK,value=value,trail=[PIVOT,SINK],
                            links=links,writes=[[p,value] for p in positions],site=SITE,slot="F1")
            json.dump(dict(constant=constant),f)
    with Path("/out/restore.pnl").open("x") as f:
        f.write(text)
    print(json.dumps(dict(table=len(positions),routing=len(reserved)-len(positions),arcs=len(links))))


if __name__=="__main__":
    prepare()
