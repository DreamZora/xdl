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


def reload(root, n=8, extra=15):
    check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD exit")
    log = (root/"td.log").read_text(errors="replace")
    check(not re.search(r"error:|warning:", log,re.I), "reload diagnostics")
    count, = re.findall(rf"Init pips completely, net num: {n}, pip num: (\d+)",log)
    text = (root/"td/check.pnl").read_text()
    check(len(edges(text)) == int(count)+extra, "PIP count")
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


def inferred():
    root = Path("/unpacked")
    text = (root/"td/design.pnl").read_text()
    log = (root/"td.log").read_text(errors="replace")
    check(not re.search("error:|warning:",log,re.I), "placement diagnostics")
    check("model gclk;" not in text and "clk_dup_1 will be routed on clock mesh" in log, "mesh")
    rows,terms,_ = endpoints(text,True)
    paths = connect(rows,terms)
    check(len(paths)==2 and all(track(path)=="0" for path in paths.values()), "original track")
    original = payload((root/"td/design.bit").read_bytes())
    actual,data = reload(Path("/repeat"),7,12)
    result = dict(same_pnl=body(text)==body(actual),changed_bits=len(pins.changes(original,data)),
                  sinks=len(terms),links=len(rows))
    print(json.dumps(result,indent=2))
    check(result["same_pnl"] and not result["changed_bits"], "changed reload")


if __name__ == "__main__":
    if Path("/unpacked").exists():
        inferred()
    else:
        primary()
