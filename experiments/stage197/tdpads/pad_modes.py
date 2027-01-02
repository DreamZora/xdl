"""Offline TD experiment: single edits to a located output pad."""
from pathlib import Path
import json
import sys

from frames import check, parse, Difference
from pads import load
from pins import at, changes

SINGLES = {
    "bypass": ("DO_DFFMODE", "NONE"),
    "rst_off": ("OUTRSTMUX", "0"),
    "ce_on": ("OUTCEMUX", "1"),
    "clk_off": ("OUTSCLKMUX", "0"),
    "tristate": ("TSMUX", "1"),
    "drive16": ("DRIVE", "16"),
    "drive2": ("DRIVE", "2"),
    "clamp": ("PCICLAMP", "ON"),
    "pull_down": ("PULLMODE", "PULLDOWN"),
}
FIRST = {"base":(), **{k:(k,) for k in SINGLES}, "restore":()}
HOLD = FIRST | {"bypassed": ("bypass", "rst_off", "ce_on"),
                "electrical": ("drive16", "clamp", "pull_down"),
                "mixed": ("tristate", "ce_on", "rst_off", "drive16", "clamp", "pull_down")}


def edit(plan, selection):
    start = plan.rindex("\n\tinstance ",0,plan.index("LOCATION:P23\n"))
    end = plan.index("\n\t}",start)
    pad = plan[start:end]
    check("model iol;" in pad and "MODE:OUT\n" in pad, "missing output")
    for item in selection:
        name, value = SINGLES[item]
        line, = [row for row in pad.splitlines() if row.strip().startswith(name+":")]
        check(line.strip() != name+":"+value, "unchanged")
        pad = pad.replace(line, "\t\t\t"+name+":"+value)
    return plan[:start]+pad+plan[end:]


def prepare(plan, cases):
    adc = Path("/source.adc").read_bytes()
    for name, edits in cases.items():
        root = Path("/out",name)
        root.mkdir()
        for ext,content in (("pnl",edit(plan,edits).encode()),("adc",adc)):
            with (root/(name+"."+ext)).open("xb") as stream:
                stream.write(content)
    return dict(cases=len(cases))


def observe(plan, cases, report):
    origin = parse(Path("/original.bit").read_bytes(),"yadan_blink")
    groups = {}
    rows = report["edits"] = {}
    for name, edits in cases.items():
        directory = Path("/sample",name,name)
        try:
            data = load(directory,edit(plan,edits),())
        except Difference as error:
            rows[name] = dict(rejected=str(error))
            continue
        delta = changes(data,origin)
        rows[name] = dict(changed=len(delta), cleared=sum(at(origin,p) for p in delta))
        if not edits:
            check(not delta, "no-op")
        else:
            groups[name] = {p:at(origin,p) for p in sorted(delta)}
    check(rows["restore"] == rows["base"] == dict(changed=0,cleared=0), "restoration")
    with Path("/out/edits.json").open("x") as dst:
        json.dump(groups,dst)
    return groups


if __name__ == "__main__":
    output = {}
    try:
        source = Path("/source.pnl").read_text()
        if sys.argv[1]=="controls":
            output = prepare(source,HOLD)
        elif sys.argv[1]=="prepare":
            output = prepare(source,FIRST)
        else:
            observe(source,FIRST,output)
    finally:
        print(json.dumps(output,indent=2))
