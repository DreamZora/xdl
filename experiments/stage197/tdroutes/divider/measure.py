"""Validate detours, then install only cross-location matches at their measured offsets."""
from pathlib import Path
import json
import re

import check as reference
from frames import check, parse
from inspect_routes import nets, key
from pins import at, changes
from predict import predictor
from readback import reject
from system_check import compare_text
from tiles import split


def terminals(paths):
    return sorted((a,b) for a,b in paths if "slice[" in b or "slice[" in a)


def compare(original, values):
    check(original == values, "changed selector")


def read(label, top):
    root = Path("/vendor", label)
    log = (root/"td.log").read_text(errors="replace")
    check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0 and
          not re.search(r"error:|warning:",log,re.I) and 'start command "read_adc ./original.adc"' in log
          and 'start command "route' not in log, "TD diagnostics")
    original = Path("/requested", label+".pnl").read_text()
    current = (root/"td/check.pnl").read_text()
    compare_text(original, current)
    return dict(nets(current)), parse((root/"td/design.bit").read_bytes(),top)


def verify(result):
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    obs = json.loads(Path("/samples.json").read_bytes())
    index = json.loads(Path("/requested/index.json").read_bytes())
    batches = json.loads(Path("/batches.json").read_text())
    check(len(index)==13, "targeted samples")
    data = {(name,src):records for name,src,records in obs["samples"]}
    heads = obs["heads"]
    offsets = {name:v["offsets"] for name,v in heads.items()} | obs["tails"]
    samples = result["samples"] = []
    for label, (case, net, position, name, driver) in index.items():
        top = case.split("/")[0]
        current, image = read(label, top)
        prior, restored = read("restore"+label, top)
        original = parse(Path("/original",case).read_bytes(),top)
        check(restored == original, "restoration")
        check(set(prior) == set(current) and [n for n in prior if prior[n] != current[n]] == [net], "changed nets")
        check(terminals(prior[net]) == terminals(current[net]), "changed terminals")
        src, = [a for a,b in current[net] if b == position]
        check(key(src,position) == (name,(0,0,driver)), "wrong selected source")
        check(position not in obs["excluded"][name], "used target position")
        x,y,_ = split(position)
        base = locate(f"x{x}y{y}z0")[0]
        observed = [at(image,base+p) for p in offsets[name]]
        samples.append(dict(case=label, width=len(observed), changed=len(changes(restored,image)),
                            consistent=all(old==observed for _,_,old in data[name,driver])))
        data[name,driver].append((label,position,observed))
    batches["detours"] = list(index)
    output = {}
    targets = result["targets"] = []
    faults = result["faults"] = []
    for (name,driver), group in data.items():
        # First two distinct sites in file order versus all further sites.
        ordered = list(dict.fromkeys(site for _,site,_ in group))
        train = [v for _,s,v in group if s in ordered[:2]]
        held = [v for _,s,v in group if s not in ordered[:2]]
        places = len(ordered)
        codes = {tuple(c) for _,_,c in group}
        check(all(s not in obs["excluded"][name] for _,s,_ in group), "target leakage")
        accepted = places >= 3 and len(codes)==1 and any(train[0])
        targets.append(dict(sites=places, records=len(group), variants=len(codes), valid=bool(accepted),
                            held_out=len(held), groups={
                                batch:sum(case in names for case,_,_ in group)
                                for batch,names in batches.items()}))
        if not accepted:
            continue
        for record in held:
            compare(train[0], record)
        faults.append(reject("changed selector", compare, train[0], [1-held[0][0], *held[0][1:]]))
        compare(train[0], held[0])
        if name not in output:
            output[name] = dict(offsets=offsets[name], codes=heads[name]["seen"] if name in heads else [])
        known = {tuple(s):tuple(c) for s,c in output[name]["codes"]}
        if (0,0,driver) in known:
            check(known[0,0,driver] in codes, "wrong held code")
        else:
            output[name]["codes"].append([[0,0,driver],list(next(iter(codes)))])
    with Path("/out/targeted.json").open("x") as dst:
        json.dump(output, dst)
    result["verified"] = sum(row["valid"] for row in targets)
    check(result["verified"] == 13 and all(s["consistent"] for s in samples), "incomplete trial")
    result["restored"] = True


if __name__ == "__main__":
    result = {}
    try:
        verify(result)
    finally:
        print(json.dumps(result,indent=2))
