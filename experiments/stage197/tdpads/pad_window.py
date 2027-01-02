"""Extend connected-9 with explicit pad observations; all transmission inputs belong to the audit."""
import json
from pathlib import Path
import re
import sys

from frames import check, parse
from literal import declaration
from pins import changes, at
from prior import CASES
import scope


def load():
    groups = json.loads(Path("/extra.json").read_bytes())
    check(groups.keys() == {"P23","led"} and len(groups["P23"]) == 4 and len(groups["led"]) == 6,
          "explicit pad controls")
    return scope.claim((name,dict(items)) for name,items in groups.items())


def compile_part():
    table = scope.load("/old.toml")
    before = scope.footprint(table)
    groups = load()
    check(len(before) == 4205, "old window")
    for key, settings in groups.items():
        site, = [s for s in table["sites"] if s["name"]==key]
        check(before.isdisjoint(settings), "already covered")
        if key=="led":
            check(site["pad"]=="23" and site["mode"]=="exit", "not the LED pin")
        else:
            check(site["mode"]=="replica" and site["pins"]["stored"]=="led", "wrong output register")
        site["writes"] += [dict(bit=p,value=bool(v)) for p,v in sorted(settings.items())]
    check(len(scope.footprint(table)) == 4215, "disjoint occupation")
    table["revision"] = "pad-activation-1"
    with Path("/out/device.toml").open("x") as dst:
        dst.write(declaration(table))
    other, = [s for s in table["sites"] if s["name"]=="key_n"]
    other["writes"].append(dict(bit=min(groups["P23"]),value=not groups["P23"][min(groups["P23"])]))
    with Path("/out/contradiction.toml").open("x") as dst:
        dst.write(declaration(table))
    print(json.dumps(dict(previous=len(before), extra=sum(map(len,groups.values())), owners=sorted(groups))))


def clocked(report, groups):
    controls = json.loads(Path("/candidate.json").read_bytes())["tests"]
    disable = {int(p) for name in ("ce_on","rst_off") for p in controls[name]}
    check(len(disable)==2, "control pair")
    selected = groups["P23"] | groups["led"]
    outputs = report["clocked"] = {}
    for variant in ("simple","reset"):
        for pin in (23,27):
            name = f"{variant}-{pin}"
            root = Path("/clocked",name)
            sample = json.loads((root/"sample.json").read_bytes())
            check(sample["steps"][0]["exit_code"] == 0 and sample["pins"]["y"] == pin, "pin and status")
            log = (root/"td.log").read_text(errors="replace")
            check("End Stage 10 | Run Timing Status Checker" in log and "read_sdc ./probe.sdc" in log
                  and not re.search("warning:|error:",log,re.I), "clock and DRC")
            plan = (root/"td/design.pnl").read_text()
            block, = [s.split("\n\t}")[0] for s in plan.split("\n\tinstance ")[1:]
                      if f"LOCATION:P{pin}\n" in s.split("\n\t}")[0]]
            actual = dict(re.findall(r"^\s+(\w+):(.+)$",block,re.M))
            check(dict(MODE="OUT", IOTYPE="LVCMOS33", DRIVE="8", DO_DFFMODE="FF", TSMUX="0",
                       OUTCEMUX="1" if variant=="simple" else "CE", OUTSCLKMUX="CLK",
                       OUTRSTMUX="0" if variant=="simple" else "RST").items() <= actual.items(),
                  "wrong output terminal")
            image = parse((root/"td/design.bit").read_bytes(), "yadan_blink")
            if pin==23:
                check(all(at(image,p)==value^(variant=="simple" and p in disable)
                          for p,value in selected.items()), "clocked mismatch")
            else:
                # The other pad has its own controls. Require the six P23
                # assertions to disappear, not a guessed P27 address map.
                check(not any(at(image,p) for p,v in selected.items() if v), "still driven")
            outputs[name] = dict(controlled=variant=="reset", checked=10 if pin==23 else 6)


def compare(report):
    groups = load()
    clocked(report, groups)
    original = scope.load("/old.toml")
    table = scope.load("/native/data/device.toml")
    positions = scope.footprint(original)
    active = scope.footprint(table)
    check(len(positions) == 4205 and len(active) == 4215, "projection extent")
    discovered = json.loads(Path("/correlation.json").read_bytes())
    matches = {item["pos"] for item in discovered.values() if sum(item["transitions"])==140}
    check(matches == {p for group in groups.values() for p,v in group.items() if v}, "distinct candidate")
    report.update(revision=Path("/native/revision.txt").read_text().strip(), board="not_run",
                  timing="not_verified", independent_matches=len(matches), cases={})
    for name,(key,_,_,amount) in CASES.items():
        left = Path("/baseline",name,"delivery")
        right = Path("/native",name,"delivery")
        for item in ("circuit.json","layout.json"):
            check((left/item).read_bytes()==(right/item).read_bytes(), "wiring changed")
        before,used = scope.active(original,left,key)
        after,actual = scope.active(table,right,key)
        vendor = parse(Path("/target",name+".bit").read_bytes(),"yadan_blink")
        edits = scope.additions(used,actual,positions,active)
        row = report["cases"][name] = scope.audit_expansion(before,after,vendor,positions,groups,committed=edits)
        check(row["added_ones"]==6 and row["remaining_ones"]==43,"incorrect difference")
        if name=="base":
            report["faults"] = scope.faults(before,after,vendor,positions,groups,edits)
            source, first = vendor, after
            raw = (right/"image.bit").read_bytes()
        moved = changes(after,first)
        check(moved==changes(vendor,source) and len(moved)==amount,"parameter change")
        row["changed"] = len(moved)
    check((right/"image.bit").read_bytes()==raw==Path("/native/recover/delivery/image.bit").read_bytes(),
          "restoration")
    report.update(restored=True, conflict="E_IMPLEMENT")


if __name__ == "__main__":
    if sys.argv[1]=="prepare":
        compile_part()
    else:
        result = {}
        try:
            compare(result)
        finally:
            print(json.dumps(result,indent=2))
