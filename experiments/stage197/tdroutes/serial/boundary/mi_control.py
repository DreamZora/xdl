"""Probe only a feeder, then only its receiving pin. Opens have no behavioral meaning."""
from pathlib import Path
import tomllib

from frames import check, parse
from longline import read,save,lookup
from pins import at,changes
from observe import comparable
from probes import skip

FIXTURES = {"near":("x36y26", "yadan_monitor"),"far":("x25y32","yadan_monitor")}


def experiments():
    for key,(site,design) in FIXTURES.items():
        base = Path("/"+key+".pnl").read_text()
        for action,lines in (("base",[]), ("input",[f"{site}.w1end1,{site}.mi3"]),
                             ("terminal",[f"{site}.mi3,{site}.slice[1].mi[1]"]), ("restore",[])):
            yield key+"_"+action,key,design,action,skip(base,lines)


def inputs(report):
    for name,*_,text in experiments():
        with Path("/out",name+".pnl").open("x") as f:
            f.write(text)
        with Path("/out",name+".adc").open("xb") as f:
            f.write(Path("/source.adc").read_bytes())
    report["inputs"]=8

def verify(report):
    profiles, locate = lookup()
    old = profiles["mi3"]
    offsets = sorted(next(iter(old.values())))
    prior = read("/deltas.json")
    check(prior["first_mi3"]==prior["alternate_mi3"],"different reference")
    additional, = set(prior["first_mi3"][2])-set(offsets)
    offsets.append(additional)
    observed={}
    for key, samples in read("/samples.json"):
        source = tuple(key)
        for row in samples:
            code = row["code"]
            check(observed.setdefault(source,code)==code, "unstable source")
            if source in old:
                check(code[:-1]==[old[source][p] for p in offsets[:-1]], "prior source")
    check(old.keys()<=observed.keys(), "incomplete review")
    selected = observed[0,0,"w1end1"]
    check(list(observed.values()).count(selected)==1 and selected[-1]==1, "same value")
    check(len(selected)==4 and len(observed)==8, "four-location choice")
    report["changes"] = stats = {}
    for name,key,design,action,request in experiments():
        root = Path("/vendor",name)
        log = (root/"td.log").read_text(errors="replace").lower()
        check(read(root/"sample.json")["steps"][0]["exit_code"]==0 and
              "warning:" not in log and "error:" not in log, "reload")
        check(comparable(request)==comparable((root/"td/check.pnl").read_text()), "PNL drift")
        original = parse(Path("/"+key+".bit").read_bytes(),design)
        frame = parse((root/"td/design.bit").read_bytes(),design)
        delta = changes(frame,original)
        base = locate(FIXTURES[key][0]+"z0")[0]
        required = {base+p for p,v in zip(offsets,selected,strict=True) if v}
        expected = required if action=="input" else set()
        stats[name] = dict(changes=len(delta),expected=len(expected),missing=len(expected-delta),
                           unexpected=len(delta-expected))
        check([at(original,base+p) for p in offsets]==selected, "independent source")
    check(all(not r["missing"] and not r["unexpected"] for r in stats.values()), "wrong response")
    model = tomllib.loads(Path("/prior.toml").read_text())
    used = {w["bit"] for s in model["sites"]+model["switches"] for w in s.get("writes",())}
    switches = [s for s in model["switches"] if s["to"].endswith("_mi3")]
    switch, = switches
    dst = switch["to"]
    check(dst=="x36y26_mi3" and switch["from"]=="x37y26_w1beg1","physical path")
    anchor=locate("x36y26z0")[0]
    positions=[anchor+d for d in offsets]
    check(positions[-1] not in used and len(used)==12707, "ownership")
    check({w["bit"]:w["value"] for w in switch["writes"]}==
          dict(zip(positions[:-1],selected[:-1],strict=True)), "existing bits")
    link = dict(src=switch["from"],positions=positions,codes=list(observed.values()),
                writes=list(zip(positions,selected,strict=True)))
    report["selection"]=dict(known=len(old), active_sources=len(observed), previous=len(offsets)-1,
                             positions=len(offsets), matches=list(observed.values()).count(selected))
    save("extra",dict(upgrades={dst:link}))


if __name__=="__main__":
    import sys,json
    report={}
    try:
        (inputs if sys.argv[1]=="mi-inputs" else verify)(report)
    finally:
        print(json.dumps(report,indent=2))
