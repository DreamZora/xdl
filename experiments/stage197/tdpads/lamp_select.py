"""Train pad occupancy only on separately compiled constant and feedthrough outputs."""
from pathlib import Path
import json
import re
import sys
import tomllib

from frames import check, parse
from pins import at, changes


def pads(name, pin, report):
    root = Path("/static",f"{name}-{pin}")
    record = json.loads((root/"sample.json").read_bytes())
    check(record["steps"][0]["exit_code"] == 0 and record["pins"]["y"] == pin, "sample")
    log = (root/"td.log").read_text(errors="replace")
    check('start command "report_route_status -drc' in log and "End Stage 10 | Run Timing Status Checker" in log,
          "DRC command")
    warnings = re.findall(r"^.*(?:warning:|error:).*$",log,re.I|re.M)
    text = (root/"td/design.pnl").read_text()
    location = f"P{pin}"
    site, = [s.split("\n\t}")[0] for s in text.split("\n\tinstance ")[1:] if "LOCATION:"+location+"\n" in s.split("\n\t}")[0]]
    attrs = dict(re.findall(r"^\s+(\w+):(.+)$",site,re.M))
    check("model iol;" in site and attrs["DRIVE"]=="8" and attrs["PULLMODE"]=="NONE" and
          attrs["IOTYPE"]=="LVCMOS33" and attrs["SLEWRATE"]=="SLOW", "pad options")
    check(attrs["MODE"] == ("BI" if name=="enable" else "OUT"), "direction")
    check(attrs["TSMUX"] == ("INV" if name=="enable" else "0"), "enable")
    check(f"output y "+("x1y0_3 pb1d;" if pin==23 else "x6y0_0 pb6a;") in text, "placement")
    image = parse((root/"td/design.bit").read_bytes(),"yadan_blink")
    if name in ("clock","registered"):
        check(warnings and all("TMST-7700" in line for line in warnings), "unexpected diagnostic")
        report[f"{name}-{pin}"] = dict(register=attrs.get("DO_DFFMODE"), excluded="TMST-7700")
        return None
    check(not warnings and "DO_DFFMODE" not in attrs, "unusable control")
    if name == "high":
        check("\n\tnet " not in text, "routed constant")
    report[f"{name}-{pin}"] = dict(register=False, tri=name=="enable",
                                  active=sum(int.from_bytes(r,"big").bit_count() for r in image))
    return image


def candidate(report):
    rows = report["cases"] = {}
    images = {name:[pads(name,pin,rows) for pin in (23,27)]
              for name in ("high","low","direct","enable","clock","registered")}
    def stronger(a,b):
        return {p for p in changes(a,b) if at(a,p)}
    options = {name:stronger(*images[name]) for name in ("high","low","direct","enable")}
    constant = options["high"] & options["low"] & options["direct"]
    base = parse(Path("/original.bit").read_bytes(),"yadan_blink")
    single = {k:{int(p):v for p,v in vals.items()}
              for k,vals in json.loads(Path("/learn.json").read_bytes()).items()}
    graph = tomllib.loads(Path("/before.toml").read_text())
    occupied = {w["bit"] for s in graph["sites"] + graph["switches"] for w in s.get("writes",[])}
    occupied.update(graph["modes"]["ten"]["nodes"][0]["offsets"])
    check(len(occupied)==4205, "old footprint")
    fields = {k: {p:v for p,v in points.items() if p not in occupied} for k,points in single.items() if points}
    report["single"] = {k:len(v) for k,v in fields.items()}
    report["stronger"] = {k:len(v) for k,v in options.items()}
    report["common"] = dict(all=len(constant), known=len(constant & occupied),
                            switched_enable=len(constant - options["enable"]),
                            same_in_hand=sum(at(base,p) for p in constant))
    extras = constant-occupied-set().union(*fields.values())
    report["unclassified"] = len(extras)
    report["shared_with_bidirectional"] = len(extras & options["enable"])
    with Path("/out/candidate.json").open("x") as dst:
        json.dump(dict(common=sorted(extras), tests=fields,
                       static={k:sorted(v) for k,v in options.items()}),dst)


if __name__ == "__main__":
    result = {}
    try:
        candidate(result)
    finally:
        print(json.dumps(result,indent=2))
