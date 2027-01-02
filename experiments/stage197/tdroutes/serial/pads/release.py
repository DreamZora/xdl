"""Remove the endpoint and the two halves of a P52 clock spur separately."""
from pathlib import Path
import json
import sys

from port_edits import normalize, plan, replace
from frames import check, parse
from pins import changes, at

SPUR = ("x16y18.hspx3r","x40y18.vpbx3t","x40y18.iovpbx3t","x40y20.iogclk3",
        "x40y20.osclkswi1","x40y20.pad[1].osclk")
CASES = dict(base="", tip="4", left="01", right="234", spare="012", both="01234", restore="")


def plans():
    for label in ("serial","direct"):
        original = plan(label)
        for name,cuts in CASES.items():
            text = original
            for position in map(int,cuts):
                line = "\t\t\t"+SPUR[position]+","+SPUR[position+1]+";\n"
                text = replace(text,line,"")
            yield label+"_"+name,label,text


def emit():
    rows = 0
    for name,label,text in plans():
        folder = Path("/out",name)
        folder.mkdir()
        with (folder/(name+".pnl")).open("x") as stream:
            stream.write(text)
        with (folder/(name+".adc")).open("xb") as stream:
            stream.write(Path("/serial.adc").read_bytes())
        rows += 1
    print(json.dumps(dict(plans=rows)))


def inspect(report):
    from inspect_pads import read
    sites = json.loads(Path("/sites.json").read_bytes())
    links = json.loads(Path("/clock.json").read_bytes())["links"]
    old = {p for item in links.values() for p,v in item.get("writes",[])}
    old.update(p for group in sites["pads"].values() for p,v in group)
    old.update(p for item in sites["links"].values() for p,v in item["writes"])
    wire = SPUR[1].replace(".","_")
    check(links[wire]==dict(src="x16y18_hspx3r",fixed=True),"unexpected candidate")
    port = {p for p,v in links["x40y20_osclkswi1"]["writes"] if v}
    branch = {p for p,v in links["x40y18_iovpbx3t"]["writes"] if v}
    check(len(port)==2 and len(branch)==1,"previous codes")
    rows = {}
    for label in ("a00","a03"):
        def fetch(name):
            wanted = normalize(Path("/plans",label+"_"+name+".pnl").read_text())
            return read(Path("/cuts",label+"_"+name),wanted)
        initial = fetch("base")
        check(initial==fetch("restore"),"prior recovery")
        text = Path("/plans",label+"_base.pnl").read_text()
        for num,part,want in ((13,1,branch),(14,0,set()),(15,2,set()),(16,3,port)):
            name = "arc"+str(num)
            line = "\t\t\t"+SPUR[part]+","+SPUR[part+1]+";\n"
            check(replace(text,line,"")==Path("/plans",label+"_"+name+".pnl").read_text(),"spur")
            check(changes(initial,fetch(name))==want,"single")
        rows[label] = initial
    group = {name:read(Path("/samples",name,name),text) for name,_,text in plans()}
    first = changes(group["serial_base"],group["serial_left"])-branch
    check(len(first)==1 and old.isdisjoint(first),"known contact")
    for label,image in rows.items():
        check(all(at(image,p) for p in first),"missing prior bit")
    for label in ("serial","direct"):
        source = parse(Path("/"+label+".bit").read_bytes(),"yadan_monitor")
        effects = report[label] = {}
        for case,cuts in CASES.items():
            want = set()
            if "1" in cuts:
                want.update(branch)
            if "3" in cuts:
                want.update(port)
            if "1" in cuts and "0" in cuts:
                want.update(first)
            response = group[label+"_"+case]
            observed = changes(source,response)
            effects[case] = len(observed)
            check(observed==want and all(at(source,p) for p in want),"clock sharing")
    report.update(occupied=len(first),retained_single=len(rows)*4,frames=len(source))
    with Path("/out/extra.json").open("x") as out:
        json.dump(dict(clock={wire:[[p,1] for p in first]}),out)


if __name__=="__main__":
    if sys.argv[1]=="release":
        emit()
    else:
        report = {}
        try:
            inspect(report)
        finally:
            print(json.dumps(report,indent=2))
