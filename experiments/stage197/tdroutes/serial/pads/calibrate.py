"""Cross-check input and output site deltas on independent user experiments."""
from pathlib import Path
import json
import re

from frames import check, parse
from inspect_pads import read
from pins import changes, at
from port_edits import ATTRS, REVIEW, electrical, omit


def fields(text, pin):
    blocks = [block.split("\n\t}")[0] for block in text.split("\n\tinstance ")[1:]]
    instance, = [block for block in blocks if f"LOCATION:P{pin}\n" in block]
    check("model iol;" in instance, "type")
    attrs = dict(re.findall(r"^\s+(\w+):(.+)$",instance,re.M))
    check(attrs["IOTYPE"]=="LVCMOS33","voltage")
    return attrs


def ordinary(text):
    for pin in (34,50,54):
        expect = dict(MODE="IN",PULLMODE="PULLUP",HYSTERESIS="OFF",PCICLAMP="OFF",TSMUX="1")
        check(expect.items()<=fields(text,pin).items(),"input")
    expect = dict(MODE="OUT",PULLMODE="NONE",DRIVE="8",SLEWRATE="SLOW",DO_DFFMODE="FF",
                  DO_REGSET="SET",OUTRSTMUX="RST",OUTSCLKMUX="CLK",OUTCEMUX="CE",
                  TSMUX="0",SRMODE="ASYNC",PCICLAMP="OFF")
    check(expect.items()<=fields(text,52).items(),"output")


def solid(name,pin):
    folder = Path("/solid",f"{name}_{pin}")
    row = json.loads((folder/"sample.json").read_bytes())
    check(row["steps"][0]["exit_code"]==0 and row["pin"]==pin and row["name"]==name,"exit")
    log = (folder/"td.log").read_text(errors="replace")
    check('start command "report_route_status -drc' in log and
          "End Stage 10 | Run Timing Status Checker" in log and
          not re.search("warning:|error:",log,re.I),"output DRC")
    text = (folder/"td/design.pnl").read_text()
    check("output y "+("x40y20_1 pr20b;" if pin==52 else "x40y17_2 pr17c;") in text,"placement")
    attrs = fields(text,pin)
    check(attrs["MODE"]==("BI" if name=="enable" else "OUT") and
          attrs["TSMUX"]==("INV" if name=="enable" else "0"),"output direction")
    check(attrs["DRIVE"]=="8" and attrs["SLEWRATE"]=="SLOW" and attrs["PULLMODE"]=="NONE"
          and "DO_DFFMODE" not in attrs,"terminal")
    if name=="high":
        check("\n\tnet " not in text,"routed constant")
    return parse((folder/"td/design.bit").read_bytes(),"yadan_blink")


def common(report):
    runs = {}
    for name in ("high","low","direct","enable"):
        here,other = (solid(name,pin) for pin in (52,51))
        runs[name] = {p for p in changes(here,other) if at(here,p)}
    report["output_controls"] = {k:len(v) for k,v in runs.items()}
    active = runs["high"] & runs["low"] & runs["direct"]
    report["common"] = len(active)
    report["retained_on_enable"] = len(active & runs["enable"])
    return active & runs["enable"]


def removed(report,images):
    samples = {k:read(Path("/absent",k,k),text) for k,_,text in omit()}
    pairs = []
    for label in ("serial","direct"):
        for name in ("base","restore"):
            check(samples[label+"_"+name]==images[label],"input recovery")
        off = samples[label+"_off"]
        unused = samples[label+"_unused"]
        routing = changes(images[label],off)
        positions = changes(off,unused)
        check(routing and routing.isdisjoint(positions) and len(positions)==2 and
              all(at(off,p) for p in positions),"isolated input placement")
        pairs.append(positions)
        report[label] = dict(wiring=len(routing),contact=len(positions))
    check(pairs[0]==pairs[1],"unreproducible input")
    return pairs[0]


def controls(report,images):
    items = json.loads(Path("/samples/data/fields.json").read_bytes())
    check(not items.pop("restore") and not items.pop("base") and items.keys()==ATTRS.keys(),"training")
    single = {k:{int(p):v for p,v in row.items()} for k,row in items.items()}
    result = {52:{},54:{}}
    for name,row in single.items():
        pin = ATTRS[name][0]
        check(row and all(result[pin].setdefault(p,v)==v for p,v in row.items()),"polarity")
    check(single["drv2"]==single["drv12"],"drive equivalence")
    report["combined"] = {}
    for name,source,text in electrical(True):
        after = read(Path("/review",name,name),text)
        expected = set().union(*(single[item] for item in REVIEW.get(name,())))
        changeset = changes(images[source],after)
        report["combined"][name] = dict(measured=len(changeset),predicted=len(expected),
                                         disagreement=len(expected ^ changeset))
        check(changeset==expected,"combined control")
    return result


def calibrate(report):
    images = {}
    for label in ("serial","direct","enable"):
        ordinary(Path("/"+label+".pnl").read_text())
        images[label] = parse(Path("/"+label+".bit").read_bytes(),"yadan_monitor")
    result = controls(report,images)
    new = {54:removed(report,images),52:common(report)}
    for pin,extra in new.items():
        check(extra-result[pin].keys(),"empty active field")
        report["new_"+str(pin)] = len(extra-result[pin].keys())
        check(all(result[pin].setdefault(p,1)==1 for p in extra),"common polarity")
    train = json.loads(Path("/input.json").read_bytes())
    sites = json.loads(Path("/transport.json").read_bytes())["sites"]
    for pin,key,port in ((50,"key","key_n"),(34,"clock","clk")):
        rows = sites[port]+train["float_"+key]+train["schmitt_"+key]
        result[pin] = {p:int(v) for p,v in rows}
        check(len(result[pin])==5,"known inputs")
    observed = json.loads(Path("/codes.json").read_bytes())
    occupied = {p for link in observed["links"].values() for p,v in link["writes"]}
    report["sites"] = {}
    pads = observed["pads"] = {}
    for pin,wire in ((34,"x14y0_inck_2"),(50,"x40y13_q0"),(52,"x40y20_a1"),(54,"x40y35_q1")):
        entries = result[pin]
        check(occupied.isdisjoint(entries),"field conflict")
        occupied.update(entries)
        pads[wire] = sorted(entries.items())
        report["sites"][pin] = dict(total=len(entries),active=sum(entries.values()))
        for image in images.values():
            check(all(at(image,p)==v for p,v in entries.items()),"site mismatch")
    report.update(total=len(occupied),images=len(images))
    with Path("/out/selected.json").open("x") as file:
        json.dump(observed,file)


if __name__=="__main__":
    report = {}
    try:
        calibrate(report)
    finally:
        print(json.dumps(report,indent=2))
