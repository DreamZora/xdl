"""Distinguish mode controls from selector positions after independent calibration."""
from collections import Counter
import json
from pathlib import Path

import check as reference
from frames import check
from predict import predictor
from tiles import tile


def data(name):
    return json.loads(Path("/"+name+".json").read_bytes())


def review():
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    anchors = {locate(f"x{x}y{y}z0")[0] for x in range(1,40) for y in range(1,71) if tile(x,y)}
    modes = {d:(z,k) for z,fields in data("modes").items() for k,options in fields.items()
             for choice in options.values() for d,_ in choice}
    positions = {p+d for p in anchors for d in modes}
    check(len(anchors)==2450 and len(modes)==24 and len(positions)==len(anchors)*24,"mode scope")
    fields = {name:data(name)["fields"] for name in ("a0","e5")}
    overlap = {name:{(p,d) for p in anchors for d in offsets if p+d in positions}
               for name,offsets in fields.items()}
    check(not overlap["a0"],"A0 overlaps a mode")
    expected = Counter(MODE=2,DEMUX0=1,DEMUX1=1,LSFXMUX0=1,LSFXMUX1=1)
    shared = fields["e5"]
    check(Counter(modes[d][1] for d in shared if d in modes)==expected and
          len(overlap["e5"])==6*len(anchors),"E5 mode overlap")
    links = data("links")["links"]
    upgrades = data("upgrades")["upgrades"]
    exposed = Counter()
    for dst,item in (links|upgrades).items():
        keep = [i for i,p in enumerate(item["positions"]) if p not in positions]
        word = [item["writes"][i][1] for i in keep]
        candidates = [[code[i] for i in keep] for code in item["codes"]]
        check(any(word) and candidates.count(word)==1,"confounded driver")
        if dst.endswith("_e5"):
            check(len(keep)==11,"E5 width")
            exposed["choices"]+=1
            exposed["removed"]+=6
        else:
            check(len(keep)==len(item["positions"]),"other driver overlaps a mode")
    check(len(links)==53 and len(upgrades)==5 and exposed["choices"]==2,"ownership scope")
    return dict(mode_offsets=len(modes),anchors=len(anchors),a0_overlap=0,e5_shared=expected,
                e5_in_scope=exposed,remaining_bits=sum(len(v["positions"]) for v in links.values())
                -exposed["removed"],retained=len(links))


if __name__=="__main__":
    print(json.dumps(review(),indent=2))
