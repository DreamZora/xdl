"""Learn active high CE from unconnected settings; require a reverse experiment."""
import json
from pathlib import Path
import re
import tomllib

import check as reference
from enable import edits
from frames import check
from predict import predictor
from readback import reject
from reset import measure


def data(key):
    return json.loads(Path("/"+key+".json").read_bytes())


def controls(summary, locate):
    words = {}
    for tag, tile in (("first","x2y1"), ("middle","x2y2")):
        facts = measure(tag, edits, summary)
        for z in ("2","3"):
            def code(option, origin=tile):
                base = locate(origin+"z0")[0]
                return {p-base:v for p,v in facts["z"+z+option].items()}

            word = code("omit")
            check(words.setdefault(z, word) == word == code("enable"), "variable under driver change")
            check(len(word) == sum(word.values()) == 3, "constant shape")
            check({p:1-v for p,v in code("add","x3y2").items()} == word, "not reversible")
            check(code("other").keys().isdisjoint(word) and
                  len(code("low")) == 1 and code("low").items() <= word.items(), "wrong control")
    return words


def extend(word, earlier, occupied):
    check(len(earlier) == 2 and earlier.items() <= word.items(), "wrong initial code")
    extra = word.keys()-earlier.keys()
    check(not extra & occupied, "already covered")
    return sorted([p,word[p]] for p in extra)


def main(summary):
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    words = controls(summary.setdefault("changes", {}), locate)
    graph = tomllib.loads(Path("/combined.toml").read_text())
    occupied = {w["bit"] for item in graph["sites"]+graph["switches"] for w in item.get("writes", [])}
    occupied.update(graph["modes"]["ten"]["nodes"][0]["offsets"])
    check(len(occupied)==4205, "initial model")
    for tag in ("ingress","switches","selection","pad"):
        occupied.update(p for rows in data(tag).values() for p,v in rows)
    old = data("previous")
    sites = {s["name"]:s for s in graph["sites"]}
    settings = {}
    for site, previous in old.items():
        match = re.fullmatch(r"(x\d+y\d+)z([23])q[01]_(clear|load)", site)
        if not match:
            continue
        tile, z, _ = match.groups()
        origin = locate(tile+"z0")[0]
        expected = {origin+d:v for d,v in words[z].items()}
        prior = dict(previous)
        check(prior.items() <= {(w["bit"],int(w["value"])) for w in sites[site]["writes"]}, "binding")
        settings[site] = extend(expected, prior, occupied)
    distinct = {p for entries in settings.values() for p,v in entries}
    check(len(settings) == 16 and len(distinct) == 4, "unexpected L groups")
    summary.update(sites=len(settings), new=len(distinct))
    summary["faults"] = [reject("wrong initial code", extend, expected, {}, occupied),
                         reject("already covered", extend, expected, prior, occupied | distinct)]
    for label, obj in (("sites", settings), ("words", words)):
        with Path("/out",label+".json").open("x") as stream:
            json.dump(obj,stream)


if __name__ == "__main__":
    result = {}
    try:
        main(result)
    finally:
        print(json.dumps(result, indent=2))
