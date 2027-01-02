"""Audit the unmeasured residue without assigning switch codes to site outputs."""
from collections import Counter, defaultdict
from pathlib import Path
import json
import re

from coverage import records
from frames import check, parse
from readback import reject
from workloads import parse as parse_sites, truth
import sources
import tiles


def install():
    _, profiles, locate, _ = tiles.derive()
    sources.codes(profiles)
    sources.extend(profiles)
    for name, offset, values in json.loads(Path("/profiles/inferred.json").read_bytes()):
        for src,value in values:
            profiles[name].setdefault(tuple(src), {})[offset] = value
    return profiles, locate


def drivers(text):
    sites = {}
    for block in text.split("\n\tinstance ")[1:]:
        element = block.split("\n\t}")[0]
        pos = re.search(r"location (x\d+y\d+)_([0-3]);", element)
        if not pos or not re.search(r"model [ml]slice;",element):
            continue
        param = dict(re.findall(r"^\s+(\w+)[:=](.+)$",element,re.M))
        sites[pos[1]+"z"+pos[2]] = element.splitlines()[0].strip(),param
    outputs = {}
    for net in text.split("\n\tnet ")[1:]:
        attached = re.findall(r"^\s*(x(\d+)y(\d+))\.slice\[([0-3])\]\.((?:f|fx|q))\[([01])\],"
                              r"(x\d+y\d+)\.(\w+);$",net,re.M)
        for tile,x,y,z,role,lane,out,wire in attached:
            site = tile+"z"+z
            name = sites[site][0]
            port = f"{role}[{lane}]"
            pins = re.findall(r"^\s*([^,\s]+), ([^,\s]+), \[(\d+),(\d+)\] ;$", net,re.M)
            check((name,port,x,y) in pins, "not net driver")
            check(tile == out and (tile,wire) not in outputs, "duplicate outlet")
            outputs[tile,wire] = (site,role,lane)
    return sites, outputs


def attach(name, site, role, lane):
    check(name == role+str(2*int(site[-1])+int(lane)), "channel")


def contents(image, rows, value):
    check(truth(image, rows) == value, "table rows")


def main():
    profiles, locate = install()
    fields = json.loads(Path("/fields.json").read_bytes())
    origin = locate("x1y56z0")[0]
    totals = Counter()
    summary = Counter()
    report = dict(total=totals, gaps=summary, drivers=Counter(), controls=[], cases={})
    counts = defaultdict(Counter)
    pending = Counter()
    for group in json.loads(Path("/cases.json").read_text()).values():
        for design in group:
            text = (Path("/plans")/design).read_text()
            root = json.loads((Path("/stats")/design).read_text())
            top = root["case"]["top"]
            image = parse((Path("/images")/design).read_bytes(), design.split("/")[0])
            values = parse_sites(text,root["route_input"],top)
            sites, endpoints = drivers(text)
            per_design = report["cases"][design] = Counter()
            for x,y,name,src in records(design, totals):
                if src in profiles.get(name, {}):
                    per_design["predicted"] += 1
                    continue
                reason = "no_field" if name not in profiles else "unseen"
                summary[reason] += 1
                per_design[reason] += 1
                counts[reason][name] += 1
                tile = f"x{x}y{y}"
                pending[tile+"_"+name] += 1
                outlet = endpoints.get((tile,name))
                if outlet is None:
                    summary["not_site_output"] += 1
                    continue
                site,role,lane = outlet
                check(src == (0,0,f"slice[{site[-1]}].{role}[{lane}]"), "wire identity")
                attach(name,site,role,lane)
                mode, tables = values[site]
                kind = "M" if site[-1] in "01" else "L"
                props = sites[site][1]
                if role == "q":
                    report["drivers"]["registered"] += 1
                    continue
                if mode != "LOGIC":
                    report["drivers"]["non_logic"] += 1
                    continue
                if (kind=="M" and (role!="f" or props.get("MSFXMUX")=="ON")) or (
                    kind=="L" and props.get("LS"+role.upper()+"MUX"+lane) != ("LUTF" if role=="f" else "LUTG")
                ):
                    report["drivers"]["mux_or_unspecified"] += 1
                    continue
                output = ("F" if role=="f" else "G")+lane
                if output not in tables:
                    report["drivers"]["no_truth"] += 1
                    continue
                code = tables[output]
                offset = locate(site[:-1]+"0")[0]-origin
                rows = locate(site) if kind=="M" and lane=="0" else [
                    bit+offset for bit in fields[f"z{site[-1]}_{output}"]]
                contents(image, rows, code)
                if not report["controls"] and code not in (0,65535):
                    other = str(1-int(lane))
                    swap = rows.copy()
                    lo = next(i for i in range(16) if code>>i&1)
                    hi = next(i for i in range(16) if not code>>i&1)
                    swap[lo],swap[hi] = swap[hi],swap[lo]
                    report["controls"] = [
                        reject("channel",attach,name,site,role,other),
                        reject("channel",attach,name,site,"q",lane),
                        reject("table rows",contents,image,swap,code)]
                    attach(name,site,role,lane)
                    contents(image,rows,code)
                report["drivers"]["known_table"] += 1
                per_design["known_table"] += 1
    incoming = defaultdict(Counter)
    with Path("/full.dmp").open() as fp:
        for line in fp:
            source, _, row = line.partition(":")
            for dest in row.split():
                if dest in pending:
                    incoming[dest][source] += 1
    report["adjacency"] = graph = Counter()
    for dest, weight in pending.items():
        pred = incoming[dest]
        if not pred:
            graph["no_predecessor"] += weight
        elif max(pred.values()) > 1:
            graph["repeated_pair"] += weight
        elif len(pred) == 1:
            graph["single"] += weight
        else:
            graph["multiple"] += weight
    report["destinations"] = {k:dict(v.most_common()) for k,v in counts.items()}
    print(json.dumps(report,indent=2))
    check(totals["explicit"] == 157150 and totals["destinations"] == 109834 and
          summary["unseen"] == 6560 and summary["no_field"] == 25699, "scope")
    check(sum(graph.values()) == sum(report["drivers"].values())+summary["not_site_output"] == 32259
          and report["controls"], "missing coverage")


if __name__ == "__main__":
    main()
