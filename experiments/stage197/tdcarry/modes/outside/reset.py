"""Verify pad tap controls, independently of the target images."""
import json
import re
from pathlib import Path
import tomllib

from arc_fields import physical
from frames import check, parse
from pins import at, changes
from readback import payload
from storage import plans
from variants import body


def measure(tag, recipe, summary):
    plan = body(Path("/"+tag+".pnl").read_text())
    def read(raw):
        return parse(raw, "hand_blink") if tag in ("early", "late", "local", "first", "middle") else payload(raw)
    base = read(Path("/"+tag+".bit").read_bytes())
    delta = {}
    stats = summary[tag] = {}
    for label, expected in recipe(tag,plan):
        name = tag+"_"+label
        root = Path("/observed", name, name)
        check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD status")
        log = (root/"td.log").read_text(errors="replace")
        check(not re.search("error:|warning:", log, re.I) and
              "Build number = 6.2.3.218141" in log and 'start command "route' not in log, "TD diagnostic")
        check(Path("/plans",name,name+".pnl").read_text() == expected, "request")
        check(physical((root/"td/check.pnl").read_text()) == physical(expected), "physical drift")
        image = read((root/"td/design.bit").read_bytes())
        touched = changes(image, base)
        stats[label] = len(touched)
        if label in ("base","restore"):
            check(not touched, "reference changed")
        delta[label] = {p:at(base,p) for p in touched}
    return delta


def main(summary):
    observations = {tag:measure(tag, plans, summary) for tag in ("early","late","local","z2","z3")}
    direct = observations["early"]["open"]
    local = observations["local"]["open"]
    check(len(direct) == len(local) == 2 and observations["late"]["open"] == direct, "reset confirmation")
    check(sum(local.values()) == sum(direct.values()) == 2 and len(direct.keys() & local.keys()) == 1,
          "reset shared bit")
    graph = tomllib.loads(Path("/combined.toml").read_text())
    used = {w["bit"] for item in graph["sites"]+graph["switches"] for w in item.get("writes", [])}
    used.update(graph["modes"]["ten"]["nodes"][0]["offsets"])
    check(len(used) == 4205, "prior footprint")
    for item in ("ingress","switches","additional"):
        used.update(p for rows in json.loads(Path("/"+item+".json").read_bytes()).values() for p,_ in rows)
    result = {}
    for name, pair in (("p23_rst_0_0", direct),("p23_rst_1_1", local)):
        edge, = [e for e in graph["switches"] if e["name"] == name and e["to"] == "x2y0_sr0"]
        old = {w["bit"]:int(w["value"]) for w in edge["writes"]}
        check(sum(old.values()) == (1 if name == "p23_rst_0_0" else 3) and len(pair.keys() & old.keys()) == 1 and
              all(old.get(p,1) for p in pair), "different existing write")
        result[name] = [[p,v] for p,v in pair.items() if p not in old]
    first = result["p23_rst_0_0"]
    check(first == result["p23_rst_1_1"] and first[0][0] not in used, "wrong shared position")
    summary.update(options=len(result), added=len(first))
    with Path("/out/switches.json").open("x") as stream:
        json.dump(result, stream)


if __name__ == "__main__":
    report = {}
    try:
        main(report)
    finally:
        print(json.dumps(report, indent=2))
