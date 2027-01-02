"""Cross-check the relation between local access and control words outside timing-23."""
from collections import Counter, defaultdict
import json
import re
from pathlib import Path

from access import access, source
from frames import check, parse
from inferred import slices


def canonical(label):
    # Three independent same-conductor relabelings cover this one midpoint alias.
    if label == ("3","CEMUX",("ce_s3/ce3/e2mid4",1,0)):
        return ("3","CEMUX",("ce_s3/ce3/e2end4",0,0))
    return label


def confirm_alias():
    for i in range(3):
        pair = []
        for label in ("tap","restore"):
            folder = Path("/alias",label+str(i),"td")
            plan = (folder/"check.pnl").read_text()
            pair.append(parse((folder/"design.bit").read_bytes(), "yadan_monitor"))
            name = "e2mid4" if label=="tap" else "e2end4"
            check(any(name in src for dst, sources in access(plan).items() if dst.endswith(".ce3")
                      for src in sources), "alias probe")
        check(pair[0] == pair[1], "alias changes transmission")


def study(locate, read):
    confirm_alias()
    samples = read("cases")
    check(len(set(samples)) == len(samples) == 233 and "yadan_monitor/timing-23" not in samples, "samples")
    codes = read("codes")
    words = read("words")
    origin = locate("x1y56z0")[0]
    profile = defaultdict(Counter)
    reviewed = Counter()
    for i, case in enumerate(samples):
        image = Path("/history",str(i)+".bin").read_bytes()
        text = Path("/plans",case).read_text()
        incoming = access(text)
        for site, attrs in slices(text).items():
            z = site[-1]
            start = locate(site[:-1]+"0")[0]
            for key, expected in (("CEMUX","CE"),("SRMUX","SR")):
                if attrs.get(key) != expected:
                    continue
                spec = codes[z][key]
                points = [p-origin for p in spec["positions"]]
                if z in words and key == "CEMUX":
                    extra, = set(map(int,words[z]))-set(points)
                    points.append(extra)
                values = tuple((image[p//8] >> (7-p%8)) & 1 for p in (start+d for d in points))
                label = canonical((z,key,source(incoming,site,key)))
                if i < 162:
                    profile[label][values] += 1
                elif label in profile:
                    reviewed["correct" if list(profile[label])==[values] else "ambiguous"] += 1
                else:
                    reviewed["unknown"] += 1
    check(not reviewed["ambiguous"], "unstable access word")
    return profile, reviewed


def adjust(site, incoming, book, ce, profile):
    for key in ("CEMUX","SRMUX"):
        if key == "CEMUX" and not ce:
            continue
        label = canonical((site[-1],key,source(incoming,site,key)))
        options = profile[label]
        check(len(options) == 1, "unconfirmed access word")
        mask, = options.keys()
        for mode, pairs in book[key].items():
            if mode not in ("0","1"):
                for pair, bit in zip(pairs,mask,strict=True):
                    pair[1] ^= bit


def reset_close(locate, read):
    """Hold the n2 access fixed while isolating inversion and reset disable."""
    from pins import at, changes


    origin = locate("x1y56z0")[0]
    inversion = read("controls")["1"][2][0]
    controls = {}
    def normalize(text):
        body = text[text.index("Pnl Version:"):]
        body = re.sub(r"(?m)^(\s*MACRO:)(\S+)$", lambda m: m[1]+m[2].upper(), body)
        return re.sub(r"phyID=\d+","phyID", body.replace("16'H","16'h"))

    for case in ("timing-6","timing-41","timing-20","area-12"):
        samples = {}
        for variant in ("SR","0","INV","restore"):
            label = case+"-"+variant
            root = Path("/resets", label)
            check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0,
                  "reset reload")
            text = (root/"td/check.pnl").read_text()
            body = normalize(text)
            expected = Path("/requests",label+".pnl").read_text()
            check(body == normalize(expected),
                  "reset control route")
            if variant == "SR":
                initial = body
            if variant == "0":
                old, new = slices(initial), slices(body)
                site, = [s for s in old if old[s]!=new[s]]
                check(site.endswith("z1") and dict(old[site], SRMUX="0") == new[site],
                      "unexpected reset edit")
                check(source(access(initial),site,"SRMUX") in
                      (("sr1/n2end3",0,0),("sr1/n2mid3",0,1)), "reset conductor")
                position = inversion + locate(site[:-1]+"0")[0] - origin
                instance, = [s.split("\n\t}")[0] for s in initial.split("\n\tinstance ")[1:]
                             if "location "+site.replace("z","_")+";" in s.split("\n\t}")[0]]
            if variant != "SR":
                mode = "SR" if variant == "restore" else variant
                check(body == initial.replace(instance,instance.replace("SRMUX:SR","SRMUX:"+mode)),
                      "unrelated reset edits")
            samples[variant] = parse((root/"td/design.bit").read_bytes(),"yadan_monitor")
        base = samples["SR"]
        check(samples["restore"] == base and changes(base,samples["INV"]) == {position},
              "inversion or restore")
        p, = changes(base,samples["0"])
        codes = {k:at(im,p) for k,im in samples.items()}
        check(codes == {"SR":0,"INV":0,"0":1,"restore":0}, "disable polarity")
        controls[case] = p-position
    check(len(set(controls.values())) == 1, "different close location")
    return controls["timing-6"]
