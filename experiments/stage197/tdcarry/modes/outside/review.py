"""Post-calibration review: restrict checks to the measured driver and physical landing."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from arc_fields import LINKS
import check as reference
from frames import check, parse
from pins import at
from predict import predictor
from readback import reject


def data(name):
    return json.loads(Path("/"+name+".json").read_text())


def reject_wrong(image, points):
    check(all(at(image,p) == v for p,v in points.items()), "wrong value")


def measured(summary):
    seen = set()
    observed = data("outside")
    unused = {int(p) for p, record in observed.items() if sum(record["transitions"]) in (234,140)}
    counts = summary["matched"] = {}
    for label in ("clock","active","reset","sites"):
        values = data(label)
        points = set()
        for records in values.values():
            for p,v in records:
                check(v == 1 and str(p) in observed, "not in measured residue")
                points.add(p)
        check(not points & seen and not points & unused, "group overlap")
        seen.update(points)
        counts[label] = len(points)
    check(len(seen) == 25 and len(unused) == 16 and len(observed) == 41, "remaining scope")
    return seen


def connections(text):
    for source, dest in re.findall(r"^\s+(x[^,;\s]+),(x[^;\s]+);$",text,re.M):
        left, a = source.split(".",1)
        right, b = dest.split(".",1)
        if left == right:
            yield left,a,b


def enables(text):
    for block in text.split("\n\tinstance ")[1:]:
        instance = block.split("\n\t}")[0]
        if "model lslice;" not in instance or "\n\t\t\tCEMUX:1\n" not in instance:
            continue
        (tile,z), = re.findall(r"location (x\d+y\d+)_([23]);",instance)
        yield tile,z


def review(summary):
    seen = measured(summary)
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    groups = data("measure")
    tested = {tuple(row[:2]):row[2] for key,row in groups.items() if key in LINKS}
    clocks = {("gclk"+key,"clk0"):{int(d):v for d,v in pattern.items()}
              for key,pattern in data("ingress").items()}
    words = {z:{int(d):v for d,v in code.items()} for z,code in data("words").items()}
    reset = next(iter(data("reset").values()))[0][0]
    counts = summary["groups"] = {}
    touched = set()
    totals = defaultdict(Counter)
    for batch in ("seen","early","middle","late"):
        report = counts[batch] = Counter()
        for name in data(batch):
            image = parse(Path("/history",name+".bit").read_bytes(),name.split("/")[0])
            text = Path("/history",name+".pnl").read_text()
            report["files"] += 1
            queries = []
            for tile, z in enables(text):
                queries.append(("constant_L", tile, words[z]))
            for tile, src, dst in connections(text):
                if tile == "x2y0" and dst == "sr0" and src in ("s2end3","local6"):
                    queries.append(("pad_reset",None,{reset:1}))
                if (src,dst) in clocks:
                    queries.append(("clock_M",tile,clocks[src,dst]))
                if (src,dst) in tested:
                    if dst in ("a0","ce0"):
                        if tile != "x2y0":
                            continue
                        tile = "x2y1"
                    else:
                        (x,y), = re.findall(r"x(\d+)y(\d+)",tile)
                        if not (1 <= int(x) <= 39 and int(x)%8 and 1 <= int(y) <= 70):
                            continue
                    queries.append(("edge",tile,{d:1 for d in tested[src,dst]}))
            for kind,tile,code in queries:
                origin = locate(tile+"z0")[0] if tile else 0
                points = {p+origin:v for p,v in code.items()}
                wrong = sum(at(image,p)!=v for p,v in points.items())
                report[kind] += 1
                report["wrong"] += wrong
                report["bits"] += len(points)
                totals[kind].update(requests=1, bits=len(points), wrong=wrong)
                if name == "yadan_blink/default-1":
                    touched.update(seen.intersection(points))
            if name == "yadan_blink/default-1":
                reject_wrong(image, dict.fromkeys(seen,1))
                summary["fault"] = reject("wrong value", reject_wrong, image, {next(iter(seen)):0})
    summary["totals"] = totals
    summary["covered"] = len(touched)
    check(touched == seen and not any(r["wrong"] for r in counts.values()), "cross-layout difference")


if __name__ == "__main__":
    result = {}
    try:
        review(result)
    finally:
        print(json.dumps(result, indent=2))
