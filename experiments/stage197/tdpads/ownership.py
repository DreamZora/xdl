"""Confirm edits independently and write only experimentally selected settings."""
from pathlib import Path
import json
import re

from frames import parse, check
from pins import at
from pad_modes import observe, HOLD


def read(path):
    return json.loads(Path(path).read_bytes())


def samples():
    for name in ("tie-28","wire-23","wire-27","invert-23","invert-27"):
        folder = Path("/inputs",name)
        log = (folder/"td.log").read_text(errors="replace")
        check(read(folder/"sample.json")["steps"][0]["exit_code"] == 0 and
              not re.search(r"warning:|error:",log,re.I) and
              "End Stage 10 | Run Timing Status Checker" in log, "input DRC")
        plan = (folder/"td/design.pnl").read_text()
        check("output y x6y0_3 pb6d;" in plan and "LOCATION:P28\n" in plan, "output pin")
        used = name.endswith("23")
        check(("LOCATION:P23\n" in plan) == used, "input assignment")
        if name != "tie-28":
            location = "x1y0_3 pb1d;" if used else "x6y0_0 pb6a;"
            check("input a "+location in plan and "MODE:IN\n" in plan and
                  "PULLMODE:PULLUP\n" in plan, "input mode")
        yield name,parse((folder/"td/design.bit").read_bytes(),"yadan_blink")


def confirm(report):
    candidate = read("/candidate.json")
    hand = {k:{int(p):v for p,v in row.items()} for k,row in read("/learn.json").items()}
    original = parse(Path("/original.bit").read_bytes(),"yadan_blink")
    target = observe(Path("/source.pnl").read_text(),HOLD,report)
    opposite, = read("/controls.json")["negative_reset"]
    p, _ = opposite
    check(hand["rst_off"].pop(p) == 1 and not at(original,p), "different reset polarity")
    check(len(hand["rst_off"]) == 1 and len(hand["bypass"]) == 2 and len(hand["ce_on"]) == 1, "control fields")
    for name, tests in HOLD.items():
        predicted = {}
        for k in tests:
            check(predicted.keys().isdisjoint(hand[k]), "unexpected coupling")
            predicted.update(hand[k])
        if tests:
            check(predicted == target[name], "changed response "+name)
    common = candidate["common"]
    check(len(common)==2 and all(at(original,n) for n in common), "output codes")
    report["common"] = {name:sum(at(image,n) for n in common) for name,image in samples()}
    check(all(v==0 for v in report["common"].values()), "output level on input")
    extra = {"P23": [], "led": []}
    for k,group in candidate["tests"].items():
        owner = "P23" if k in ("bypass","rst_off","ce_on") else "led"
        for key,v in group.items():
            check(hand[k][int(key)] == v, "wrong single selector")
            extra[owner].append((int(key),v))
    extra["led"].extend((p,1) for p in common)
    known = {p for group in extra.values() for p,v in group if v}
    check(len(known)==6 and [len(group) for group in extra.values()]==[4,6], "coverage")
    report["selected"] = {owner:dict(width=len(group), ones=sum(v for p,v in group))
                          for owner,group in extra.items()}
    with Path("/out/extra.json").open("x") as dst:
        json.dump(extra,dst)


if __name__ == "__main__":
    result={}
    try:
        confirm(result)
    finally:
        print(json.dumps(result,indent=2))
