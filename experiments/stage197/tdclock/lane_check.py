"""Require the same placement and unchanged payload before switching physical clock tracks."""
import json
from pathlib import Path
import re

from frames import check
from readback import payload
from same import body
import pins
from trees import connect, edges, endpoints, track


def clock_site(text):
    block = text.split("\n\tinstance spine\n")[1].split("\n\t}")[0]
    check("model gclk;" in block, "buffer")
    pos, = re.findall(r"location (x\d+y\d+_\d+);",block)
    return pos


def reload(root):
    check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD exit")
    log = (root/"td.log").read_text(errors="replace")
    check(not re.search(r"error:|warning:", log,re.I), "reload diagnostics")
    count, = re.findall(r"Init pips completely, net num: 8, pip num: (\d+)",log)
    text = (root/"td/check.pnl").read_text()
    check(len(edges(text)) == int(count)+15, "PIP count")
    return text,payload((root/"td/design.bit").read_bytes())


def primary():
    first = Path("/runs/x2y3z0-0/td")
    text = (first/"design.pnl").read_text()
    raw = payload((first/"design.bit").read_bytes())
    actual,data = reload(Path("/results/0/design"))
    rows, terminals, _ = endpoints(text,False)
    after, _, _ = endpoints(actual,False)
    check(rows == after and len(connect(rows,terminals))==1, "changed clock route")
    site, moved = clock_site(text),clock_site(actual)
    report = dict(rows=len(rows), same_route=rows==after, same_placement=site==moved,
                  same_pnl=body(text)==body(actual), changed_bits=len(pins.changes(raw,data)))
    print(json.dumps(report,indent=2),flush=True)
    check(report["same_pnl"] and not report["changed_bits"], "unchanged clock reload")


if __name__ == "__main__":
    primary()
