"""Recover source-qualified reset masks from fixed-line trials."""
from pathlib import Path
import json
import re

from frames import check, parse
from mutate import RESET, LOCAL, reset, local
from pins import at, changes
from system_check import compare_text


def reload(root, name, expected):
    path = Path(root, name)
    log = (path/"td.log").read_text(errors="replace")
    check(json.loads((path/"sample.json").read_bytes())["steps"][0]["exit_code"]==0 and
          not re.search("error:|warning:",log,re.I) and 'start command "read_adc ./original.adc"' in log
          and 'start command "write_verilog ./route.v"' in log and 'start command "route' not in log,
          "reload diagnostics")
    compare_text(expected,(path/"td/check.pnl").read_text())
    return parse((path/"td/design.bit").read_bytes(),"yadan_monitor")


def audit(locate, target, fields, history):
    origin = locate("x1y56z0")[0]
    controls = json.loads(Path("/constants.json").read_text())
    positions = history["positions"]["sr1"]
    observations = {}
    for group, cases, modify in (("/sr",RESET,reset),("/cross",LOCAL,local)):
        for case, (x,y,*taps) in cases.items():
            text = Path("/plans",case).read_text()
            before = parse(Path("/bits",case).read_bytes(),"yadan_monitor")
            shift = locate(f"x{x}y{y}z0")[0]-origin
            lanes = range(4) if taps else [1]
            candidate = [controls[str(k)]["SRMUX"] for k in lanes]
            for kind in ("SR","INV","0","restore"):
                actual = reload(group,case+"-"+kind,modify(text,case,kind))
                changed = changes(actual,before)
                if kind in ("SR","restore"):
                    check(actual==before, "SR rollback")
                    continue
                check(len(changed)==len(lanes) and all(at(actual,p)==1 for p in changed), "SR change")
                offsets = {p-shift-origin for p in changed}
                expected = {p+shift for c in candidate for p,u,v in
                            zip(c["positions"],c["codes"]["SR"],c["codes"][kind],strict=True) if u!=v}
                if taps or kind=="INV":
                    check(expected==changed, "known local or inversion")
                else:
                    check(expected.isdisjoint(changed),"missing control counterexample")
                name = ("local" if taps else "endpoint")+kind
                check(observations.setdefault(name,offsets)==offsets,"unstable SR change")
    pos = [next(iter(observations["endpoint"+kind])) for kind in ("INV","0")]
    check(pos[1] in positions and pos[0] not in positions,"line ownership")
    base = locate("x35y24z0")[0]
    book = fields["x35y24z1q0"]["fields"]["SRMUX"]
    check([[base+pos[0],0]]==book["SR"][:1] and all(at(target,p)==v for p,v in book["0"]),
          "former code does not distinguish live SR")
    check([at(target,base+p) for p in pos]==[0,0],"live endpoint")
    item = dict(positions=[base+d for d in pos],codes={"SR":[0,0],"INV":[1,0],"0":[0,1]},
                route_owned=base+pos[1])
    with Path("/out/sr.json").open("x") as f:
        json.dump(item,f)
    return dict(endpoints=len(RESET),local_sources=len(LOCAL),local_layers=4,
                former_read="0",recovered="SR",shared_route_bits=1)
