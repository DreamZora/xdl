"""Replay the delivered switch identities, patches and measured independent end conditions."""
from copy import deepcopy
from pathlib import Path
import json
import re

from boundary import CASES, INPUTS, OUTPUTS
from calibrate import ordinary
from fanout import flip
from frames import check,parse
from inspect_pads import read
from pins import at,changes
from port_edits import paths
from projection import frames
from readback import reject

ROOTS = ("x39y20_e1beg3","x39y20_e2beg6","x39y20_e2beg2")
CONTACTS = ("x14y0_inck_2","x40y13_q0","x40y35_q1")


def decode(image,selected,mirrors):
    bits, taps = {}, {}
    for dst,record in selected["links"].items():
        code = [at(image,p) for p in record["positions"]]
        check(record["codes"].count(code)==1,"unknown selector")
        if "parallel" in record:
            aliases = [key for key,word in record["parallel"].items() if code==word]
            check(len(aliases)==1,"wrong input")
            alias, = aliases
            check((dst in mirrors)==(record["alias"]!=alias),"wrong tap")
        else:
            alias = record["alias"]
            check(code==[v for p,v in record["writes"]],"wrong input")
        check(not bits.keys() & set(record["positions"]),"duplicate switch")
        bits.update(zip(record["positions"],code,strict=True))
        taps[dst] = record["src"],alias
    for port,entries in selected["pads"].items():
        check(port in (*CONTACTS,"x40y20_a1"),"incorrect terminal")
        for p,v in entries:
            check(p not in bits and at(image,p)==v,"site setting")
            bits[p]=v
    check(len(bits)==58 and len(taps)==5,"inventory")
    return bits,taps


def endpoints(folder,taps,selected,bits,receipt):
    graph = receipt["device_bindings"]
    cells = json.loads((folder/"circuit.json").read_bytes())["cells"]
    layout = json.loads((folder/"layout.json").read_bytes())
    check(receipt["implementation"]=="native" and receipt["board"]=="not_run" and
          receipt["timing"]=="not_verified" and receipt["switches"]==5,"scope")
    ports = INPUTS | OUTPUTS
    nets = {}
    written = {}
    def record(element,positions):
        entries = element["writes"]
        check({w["bit"] for w in entries}==set(positions),"wrong write location")
        for w in entries:
            check(w["bit"] not in written,"duplicate write")
            written[w["bit"]] = int(w["value"])
    for cell,index in zip(cells,layout["sites"],strict=True):
        name = cell["name"]
        site = graph["sites"][index]
        wire = ports[name]
        x,y = map(int,re.match(r"x(\d+)y(\d+)_",wire).groups())
        check(name not in nets and site["pad"]==name and site["pins"]["p"]==wire and
              (site["x"],site["y"])==(x,y),"physical pad")
        writes = selected["pads"].get(wire,[]) if name in INPUTS or name=="tx_data" else []
        record(site,[p for p,v in writes])
        if cell["kind"]=="input":
            check(name in INPUTS,"wrong input")
            nets[name] = cell["outputs"]["O"]
        else:
            check(name in OUTPUTS and cell["kind"]=="output","wrong output")
            nets[name] = cell["inputs"]["I"]
    check(nets.keys()==ports.keys() and len(set(nets.values()))==6,"net count")
    graph_by_index = {(s["from"],s["index"]):s for s in graph["switches"]}
    control = {}
    for net,route in layout["routes"].items():
        for key in route:
            edge = graph_by_index[tuple(key)]
            src,dst = (graph["wires"][edge[side]] for side in ("from","to"))
            check(dst not in control and not edge["invert"] and
                  (src,edge["name"])==taps[dst],"wiring")
            check(edge["name"] not in receipt["disabled_switches"],"blocked tap")
            record(edge,selected["links"][dst]["positions"])
            control[dst] = int(net)
    check(control.keys()==taps.keys(),"wrong terminals")
    check(written==bits,"missing explicit writes")
    for name,out,root in zip(INPUTS,OUTPUTS,ROOTS+CONTACTS,strict=True):
        check(nets[name]==nets[out],"swapped roots")
        dst = OUTPUTS[out]
        while dst in control:
            check(control.pop(dst)==nets[out],"signal")
            dst = taps[dst][0]
        check(dst==root,"root")
    check(not control,"unrelated edge")


def reference():
    identity = json.loads(Path("/identity.json").read_bytes())
    case = identity["case"]
    check(case["design"]=="yadan_monitor" and case["strategy"]=="timing" and case["seed"]==23
          and identity["steps"][0]["exit_code"]==0,"reference")
    text = Path("/target.pnl").read_text()
    ordinary(text)
    for name in ("clk x14y0_2 pb14c","key_n x40y14_3 pr14d","rx x40y35_1 pr35b","tx x40y20_1 pr20b"):
        check(name+";" in text,"pin identity")
    for pair in ("x14y0.inck_2,x14y0.gclkiob_5","x40y14.pad[3].di,x40y13.q0",
                 "x40y35.pad[1].di,x40y35.q1"):
        check(text.count(pair+";")==1,"root link")
    for src,dst in (("e1end3","a1"),("e2mid6","local5"),("local5","ce1"),("e2mid2","local6"),
                    ("local6","sr1"),("a1","pad[1].do[0]"),("ce1","pad[1].ce"),("sr1","pad[1].rst")):
        check(text.count(f"x40y20.{src},x40y20.{dst};")==1,"terminal link")
    return parse(Path("/target.bit").read_bytes(),"yadan_monitor")


def compare(stats):
    selected = json.loads(Path("/selected.json").read_bytes())
    vendor = reference()
    expected,normal = decode(vendor,selected,())
    stats.update(bits=len(expected),active=sum(expected.values()),frames=len(vendor),
                 target="timing-23",board="not_run",timing="not_verified",cases={})
    check(len(vendor)==1259,"frame count")
    shifts = {}
    for label,dst in (("enable","x40y20_local5"),("direct","x40y20_local6")):
        runs = {key:read(Path("/paths",key,key),text) for key,source,text in paths()
                if source==label and key.endswith(("_base","_parallel"))}
        before,after = (runs[label+"_"+item] for item in ("base","parallel"))
        shifts[dst] = changes(before,after)
        check(len(shifts[dst])==2 and all(at(before,p)==expected[p] for p in shifts[dst]),"tap delta")
    native = Path("/native")
    stats["revision"] = (native/"revision.txt").read_text().strip()
    check(json.loads((native/"status.json").read_bytes())==dict(base="delivered",ce="delivered",
          sr="delivered",both="delivered",cut="E_IMPLEMENT",restore="delivered"),"status")
    for name,mirrors in (CASES | {"restore":()}).items():
        if name=="cut":
            check(not (native/name/"delivery").exists(),"cut published")
            stats["cases"][name]="E_IMPLEMENT"
            continue
        folder = native/name/"delivery"
        raw = (folder/"image.bit").read_bytes()
        image = frames(raw)
        bits,taps = decode(image,selected,mirrors)
        delta = set().union(*(shifts[k] for k in mirrors))
        check({p for p,v in bits.items() if at(vendor,p)!=v}==delta,"difference from TD")
        check(sum(int.from_bytes(b,"big").bit_count() for b in image)==sum(bits.values()),"other writes")
        receipt = json.loads((folder/"report.json").read_bytes())
        endpoints(folder,taps,selected,bits,receipt)
        if name=="base":
            baseline = raw
            wrong = deepcopy(normal)
            wrong["x40y20_a1"] = ("wrong",wrong["x40y20_a1"][1])
            stats["faults"] = [reject("wiring",endpoints,folder,wrong,selected,bits,receipt)]
            inverted = deepcopy(receipt)
            data, = [sw for sw in inverted["device_bindings"]["switches"]
                     if sw["name"]=="x40y20_e1end3"]
            data["invert"] = True
            reject("wiring",endpoints,folder,taps,selected,bits,inverted)
            stats["faults"].append("inverted data switch")
            zero = next(p for p,v in bits.items() if not v)
            omitted = bits.copy()
            del omitted[zero]
            stats["faults"].append(reject("missing explicit writes",endpoints,folder,taps,selected,omitted,receipt))
            for dst,row in selected["links"].items():
                stats["faults"].append(reject("unknown selector",decode,
                    flip(raw,row["positions"][0]),selected,()))
            for entries in selected["pads"].values():
                stats["faults"].append(reject("site setting",decode,flip(raw,entries[0][0]),selected,()))
        if name=="restore":
            check(raw==baseline,"restoration")
        if mirrors:
            reject("wrong tap",decode,image,selected,())
        stats["cases"][name] = dict(changes=len(delta),predicted=len(bits),switches=len(taps))


if __name__=="__main__":
    stats = {}
    try:
        compare(stats)
    finally:
        print(json.dumps(stats,indent=2))
