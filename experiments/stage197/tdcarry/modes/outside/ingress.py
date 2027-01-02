"""Learn the M clock entry from single-edge controls, never from the divider."""
from pathlib import Path
import json
import re
import tomllib

import check as reference
from controls_check import sample
from frames import check
from pins import changes, at
from predict import predictor
from probes import clock, skip
from readback import payload, reject
from variants import body


def study(summary, locate):
    first = {}
    for tag, tile, rail, cuts in clock():
        root = Path("/original", tag)
        base = payload((root/"design.bit").read_bytes())
        text = body((root/"check.pnl").read_text())
        anchor = locate(tile+"z0")[0]
        stats = summary[tag] = {}
        for case, lines in cuts.items():
            image = sample("ingress", tag+"_"+case, skip(text, lines))
            changed = changes(base, image)
            stats[case] = len(changed)
            if case in ("leaf","endpoint","restore"):
                check(not changed, "unexpected leaf response")
                continue
            code = {p-anchor:(at(base,p), at(image,p)) for p in changed}
            check(first.setdefault(rail, code) == code and len(code) == 3, "different response")
            check(all(levels == (1,0) for levels in code.values()), "direction")
    union = first[0].keys() | first[3].keys()
    common = first[0].keys() & first[3].keys()
    summary.update(width=len(union), shared_ones=len(common))
    check(len(union) == 5 and len(common) == 1, "unexpected mixed code")
    return {rail:{d:int(d in marked) for d in union} for rail, marked in first.items()}


def extend(settings, prior, protected):
    overlap = prior.keys() & settings.keys()
    check(all(prior[p] == settings[p] for p in overlap), "contradictory entry")
    candidates = settings.keys()-prior.keys()
    check(not protected.intersection(candidates), "clock overlap")
    return sorted([p,settings[p]] for p in candidates)


def main(summary):
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    codes = study(summary, locate)
    graph = tomllib.loads(Path("/combined.toml").read_text())
    used = {w["bit"] for item in graph["sites"]+graph["switches"] for w in item.get("writes", [])}
    used.update(graph["modes"]["ten"]["nodes"][0]["offsets"])
    check(len(used) == 4205, "prior graph")
    other = json.loads(Path("/switches.json").read_bytes())
    used.update(p for pairs in other.values() for p, _ in pairs)
    options = {}
    for edge in graph["switches"]:
        match = re.fullmatch(r"(x\d+y\d+)m([03])", edge["name"])
        if not match:
            continue
        tile, rail = match.groups()
        check(edge["to"] == tile+"m" and edge["from"] == tile.split("y")[0]+"spine"+rail, "clock direction")
        start = locate(tile+"z0")[0]
        prior = {w["bit"]:int(w["value"]) for w in edge["writes"]}
        actual = {start+d:v for d,v in codes[int(rail)].items()}
        new = extend(actual, prior, used)
        check(len(new) == 1 and new[0][1] == 1 and prior.items() <= actual.items(), "wrong extension")
        options[edge["name"]] = new
    unique = {p for rows in options.values() for p, _ in rows}
    check(len(options) == 12 and len(unique) == 6, "clock site count")
    for k, values in options.items():
        check(options[k[:-1]+"0"] == options[k[:-1]+"3"], "not shared")
    p = next(iter(prior))
    summary["faults"] = [reject("contradictory entry", extend, {p:1-prior[p]}, prior, used),
                         reject("clock overlap", extend, actual, prior, used | unique)]
    summary.update(locations=len(unique), switches=len(options))
    for label, result in (("extra",options),("codes",codes)):
        with Path("/out",label+".json").open("x") as f:
            json.dump(result,f)


if __name__ == "__main__":
    result = {}
    try:
        main(result)
    finally:
        print(json.dumps(result, indent=2))
