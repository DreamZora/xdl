"""Isolate MSFXMUX from REG0_SD with only the independent register probes."""
import json
from pathlib import Path
import re

import check as reference
from frames import check
from pins import at, changes
from predict import predictor
from probes import plans
from readback import payload

def main(report):
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    codes = {}
    occupied = set()
    for tag, tile, z, label, expected in plans():
        key = tag+"_"+label
        root = Path("/observed",key,key)
        check(Path("/plans",key,key+".pnl").read_text() == expected, "request drift")
        log = (root/"td.log").read_text(errors="replace")
        check(not re.search("warning:|error:",log,re.I) and "Build number = 6.2.3.218141" in log and
              'start command "read_pnl ./original.pnl"' in log and
              'start command "route' not in log, "not an unmodified reload")
        check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD status")
        text = (root/"td/check.pnl").read_text()
        check(text[text.index("Pnl Version:"):] == expected, "changed controls or routes")
        sample = payload((root/"td/design.bit").read_bytes())
        if label == "base":
            base = payload(Path("/"+tag+".bit").read_bytes())
            anchor = locate(tile+"z0")[0]
            observed = {}
        diff = changes(sample,base)
        report.setdefault(tag,{})[label] = len(diff)
        row = {addr-anchor:at(sample,addr) for addr in diff}
        observed[label] = row
        if label == "restore":
            check(not observed["base"] and not observed["restore"], "base or restoration changed")
            union = observed["on"] | observed["f"] | observed["fx"]
            check(len(union)==3 and all(len(observed[k]) == 1 for k in ("on","f","fx")), "coupled mode")
            check(observed["both"] == observed["on"] | observed["fx"], "coupled output")
            check(codes.setdefault(z,observed["on"]) == observed["on"], "mode shift")
            if tag.startswith("training"):
                check(occupied.isdisjoint(union), "shared mode")
                occupied.update(union)
    check(set(codes)=={"0","1"}, "two M controls")
    with Path("/out/auxiliary.json").open("x") as out:
        json.dump(codes,out)


if __name__ == "__main__":
    result = {}
    try:
        main(result)
    finally:
        print(json.dumps(result,indent=2))
