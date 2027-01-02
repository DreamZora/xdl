"""Require the same placement and unchanged payload before switching physical clock tracks."""
import json
from collections import Counter, defaultdict
from itertools import combinations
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


def variants():
    cases = json.loads(Path("/cases.json").read_bytes())
    samples = {}
    for path in sorted(Path("/lessons").glob("*/*")):
        rows, terms, _ = endpoints(path.read_text(),True)
        for endpoint, route in connect(rows,terms).items():
            if track(route)=="3":
                samples.setdefault(endpoint,set()).add(route)
    summary = {}
    fields = {}
    for name,(tile,lanes) in cases.items():
        root = Path("/runs")/name
        text = (root/"td/design.pnl").read_text()
        log = (root/"td.log").read_text(errors="replace")
        check(not re.search("error:|warning:", log, re.I) and "model gclk;" not in text, "placement")
        original = payload((root/"td/design.bit").read_bytes())
        rows,terms,nets = endpoints(text,True)
        paths = connect(rows,terms)
        if "z" in tile:
            terminals = [f"{site[:-2]}.slice[{site[-1]}].clk" for site in (tile, lanes)]
        else:
            terminals = [f"{tile}.slice[{z}].clk" for z in lanes]
        check(set(paths)==set(terminals) and set(terms.values())=={"CLK"}, "requested sites")
        check(all(track(path)=="0" for path in paths.values()),"original path")
        choices = {}
        for endpoint in terminals:
            route, = samples[endpoint]
            choices[endpoint] = route
        occupied = {b for key,net in nets.items() if key!="clk_dup_1" for _,b in edges(net)}
        marker = "\n\t\troute\n\t\t{\n"
        start = text.index(marker,text.index("\n\tnet clk_dup_1\n"))+len(marker)
        end = text.index("\n\t\t}",start)
        result = summary[name] = {}
        toggles = {}
        for mask in (0,3,1,2,4):
            key = f"{name}-{mask}"
            desired = {ep: (choices if mask & (1<<i) else paths)[ep] for i,ep in enumerate(terminals)}
            links = []
            for route in desired.values():
                for arc in zip(("x14y0.inck_2", *route),route):
                    if arc not in links:
                        links.append(arc)
            if mask in (0,4):
                links = rows
            check(connect(links,terms)==desired, "track change")
            check(occupied.isdisjoint(b for _,b in links), "other net conflict")
            fragment = "\n".join(f"\t\t\t{a},{b};" for a,b in links)
            updated = text[:start]+fragment+text[end:]
            if mask in (0,4):
                check(updated==text, "original")
            result[str(mask)] = dict(links=len(links))
            if Path("/inputs").exists():
                for ext, content in [("pnl",updated), ("adc",(root/"truth.adc").read_text())]:
                    with (Path("/inputs")/(key+"."+ext)).open("x") as output:
                        output.write(content)
                continue
            path, = Path("/results").glob("*/"+key)
            actual,image = reload(path,7,12)
            check(body(actual)==body(updated), "changed connection or attribute")
            observed,sinks,_ = endpoints(actual,True)
            check(sinks==terms and connect(observed,sinks)==desired, "wrong output route")
            toggles[mask] = pins.changes(image,original)
            result[str(mask)]["changed"] = len(toggles[mask])
            if mask in (0,4):
                check(not toggles[mask],"original transfer")
        if toggles:
            total = toggles[1] | toggles[2] | toggles[3]
            observed = defaultdict(dict)
            for bit in total:
                pattern = "".join(str(int(bit in toggles[k])) for k in (1,2,3))
                observed[pattern][bit] = pins.at(original,bit)
            result["patterns"] = {k:len(v) for k,v in sorted(observed.items())}
            if "z" in tile and tile[:-2] != lanes[:-2]:
                continue
            check(result["patterns"]=={"011":4,"101":4,"001":6,"111":6}, "branch patterns")
            if tile in fields:
                check(observed==fields[tile], "different slice within half")
                result["same_half_fields"]=True
            fields[tile] = observed
    if len(fields)>1:
        summary["shared"] = shared = {}
        for key in ("101","011","001","111"):
            rows = [f[key] for f in fields.values()]
            common = set.intersection(*(set(row) for row in rows))
            check(all(len({r[p] for r in rows})==1 for p in common),"inconsistent common setting")
            shared[key] = dict(all_positions=len(common), unique_positions=len(set.union(*(set(r) for r in rows))),
                               pair_counts=[len(a.keys()&b.keys()) for a,b in combinations(rows,2)])
        summary["xor_errors"] = len(toggles[1]^toggles[2]^toggles[3])
    print(json.dumps(summary,indent=2))


if __name__ == "__main__":
    if Path("/unpacked").exists():
        inferred()
    elif Path("/cases.json").exists():
        variants()
    else:
        primary()
