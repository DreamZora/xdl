"""Independently check a reflected exit on three non-target clocked designs."""
from pathlib import Path
import json
import re
import sys

from frames import check, parse
from pins import at, changes

COLUMNS = dict(plans=3, fit=2, review=3)
CASES = {**{label+tag:(label,tag) for label in COLUMNS for tag in ("base","mid")},
         "other":("plans","other"), "track":("plans","track"), "restore":("plans","base")}


def variants(label, tag):
    raw = Path("/"+label+".pnl").read_text()
    x = COLUMNS[label]
    old = f"x{x}y1.n2end4"
    target = f",x{x}y1.local1;"
    check(raw.count(old+target) == 1, "actual source")
    replacement = dict(base=old, mid=f"x{x}y0.n2mid4",
                       other=f"x{x}y1.n2mid4", track=f"x{x}y1.n2end5")[tag]
    return raw.replace(old+target, replacement+target)


def normalize(text):
    body = text[text.index("Pnl Version:"):]
    body = body.replace("16'h","16'H")
    body = re.sub(r"MACRO:(\w+)",lambda m: m[0].upper(),body)
    return re.sub(r"phyID=\d+", "phyID", body)


def produce(report):
    for name, (label, tag) in CASES.items():
        with Path("/out", name+".pnl").open("x") as f:
            f.write(variants(label,tag))
        with Path("/out", name+".adc").open("xb") as f:
            f.write(Path("/"+label+".adc").read_bytes())
    report["requests"] = len(CASES)


def inspect(report):
    from alias import wires
    import gaps
    import learn
    profiles, locate = gaps.install()
    learn.extend(profiles)
    codes = profiles["local1"]
    original = codes[(0,0,"n2end4")]
    check({key for key,row in codes.items() if row == original} ==
          {(0,0,"n2end4"), (0,-1,"n2mid4")}, "code class")
    incident = {f"x{x}y1_local1":[] for x in set(COLUMNS.values())}
    with Path("/full.dmp").open() as f:
        for line in f:
            src, colon, rest = line.partition(":")
            if colon and "y1_local1" in rest:
                for dst in rest.split():
                    if dst in incident:
                        incident[dst].append(src)
    for name, (label, tag) in CASES.items():
        root = Path("/vendor", "td-"+name, "design")
        result = json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"]
        log = (root/"td.log").read_text(errors="replace").lower()
        case = report[name] = dict(exit=result, errors=log.count("error:"), warnings=log.count("warning:"))
        if result:
            continue
        plan = (root/"td/check.pnl").read_text()
        check(normalize(plan) == normalize(variants(label,tag)), "reload changed spelling")
        before = parse(Path("/"+label+".bit").read_bytes(), "hand_blink")
        after = parse((root/"td/design.bit").read_bytes(), "hand_blink")
        delta = changes(after, before)
        x = COLUMNS[label]
        dst = f"x{x}y1_local1"
        net, = [n for n in wires(plan) if dst in n]
        check([node for node in incident[dst] if node in net] == [f"x{x}y0_s2beg4"], "wrong predecessor")
        check(f"x{x}y1_s1beg1" in net, "missing outgoing edge")
        base = locate(f"x{x}y1z0")[0]
        check(all(at(before, base+p) == v for p,v in original.items()), "hand baseline")
        lookup = dict(base=(0,0,"n2end4"), mid=(0,-1,"n2mid4"),
                      other=(0,0,"n2mid4"), track=(0,0,"n2end5"))[tag]
        changed = codes[lookup]
        predicted = {base+p for p,v in changed.items() if original[p] != v}
        case.update(changed=len(delta), predicted=len(predicted), exact=delta == predicted,
                    equal=not delta, recovered=normalize(plan)==normalize(variants(label,tag)))
    for name, (label, tag) in CASES.items():
        case = report[name]
        if tag in ("base", "mid"):
            check(not any(case[k] for k in ("exit","errors","warnings")) and case["equal"] and case["exact"],
                  "uncertain equivalent spelling")
        else:
            check(case["exit"] or not case["equal"] and case["exact"], "wrong predecessor undetected")


if __name__ == "__main__":
    report = {}
    try:
        (produce if sys.argv[1]=="inputs" else inspect)(report)
    finally:
        print(json.dumps(report,indent=2))
