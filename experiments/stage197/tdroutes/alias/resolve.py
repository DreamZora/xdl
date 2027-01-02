"""Extend only fully walked paths; keep every candidate for the local code."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import json
import sys
import tomllib

import alias
import conductors
from frames import check
import gaps
import learn
import paths
from tiles import split, tile
from witness import resolves, wire


def identity(target, source, codes, key, aliases, groups, nodes, row):
    matches = sorted(k for k, v in codes.items() if v == codes[key])
    items = []
    for k in matches:
        item = dict(key=k, direct=wire(target,k) in nodes,
                    evidence={name:sorted(obs[k].items()) for name,obs in aliases.items()})
        items.append(item)
    witness = dict(target=target, physical=source, spellings=items, code=sorted(codes[key].items()),
                   incoming=sorted(row), groups={name:len(files) for name,files in groups.items()})
    return witness


def append(plan, dst, trail):
    occupied = {p for _, row in plan["active"].values() for p in row}
    for end, item in trail.items():
        if end in plan["active"]:
            check(plan["active"][end] == item, "changed occupied edge")
        else:
            source, fields = item
            check(occupied.isdisjoint(fields), "selector overlap")
            occupied.update(fields)
            plan["active"][end] = item
            plan["choices"][end] = {source:fields}
    plan["paths"][dst] = list(trail)


def extend(table, text, profiles, locate, baseline, *, mixed=False):
    groups = alias.mentions()
    nodes, incoming = alias.graph(text, groups)
    aliases = {name:alias.evidence(files, nodes, incoming, include_edge=mixed) for name,files in groups.items()}
    check(len(baseline["paths"]) == 73, "expected original full path inventory")
    plan = deepcopy(baseline)
    claimed = {w["bit"] for s in table["sites"]+table["switches"] for w in s["writes"]}
    proofs, outcomes = {}, Counter()
    detail = []
    for network in alias.wires(text):
        missing = (network.keys() & baseline["target"].keys()) - baseline["paths"].keys()
        for dst in sorted(missing):
            root = baseline["target"][dst][2]
            trail = {}
            target = dst
            seen = []
            reason = None
            while target != root:
                check(target in network and target not in trail, "unreachable source")
                src = network[target]
                x,y,name = split(target)
                key = alias.relative(src,x,y)
                row = incoming[target]
                choices = conductors.possible(src, network, nodes, row)
                if target in baseline["passes"]:
                    check(not choices and baseline["passes"][target][0] == src, "bad pass")
                    trail[target] = baseline["passes"][target]
                    target = src
                    continue
                if len(choices) != 1:
                    reason = "uncertain edge"
                    break
                physical, = choices
                if not tile(x,y):
                    reason = "outside"
                    break
                codes = profiles.get(name,{})
                if key not in codes:
                    reason = "unknown source"
                    break
                if sum(row == codes[key] for row in codes.values()) > 1:
                    proof = identity(target, physical, codes, key, aliases, groups, nodes, row)
                    good = resolves(proof, target, physical, codes, codes[key], row)
                    detail.append(proof)
                    seen.append(target)
                    if not good:
                        reason = "unresolved"
                        break
                    proofs[target] = proof
                base = locate(f"x{x}y{y}z0")[0]
                values = {base+p:v for p,v in codes[key].items()}
                check(claimed.isdisjoint(values) and any(values.values()), "occupied field")
                trail[target] = physical, values
                target = physical
            if seen:
                detail[-1]["stop"] = dict(pin=dst, reason=reason, target=target, source=network[target] if reason else None)
                outcomes[reason or "complete"] += 1
                if reason is None:
                    append(plan, dst, trail)
    check(sum(outcomes.values()) == 4 and len(detail) == 4, "changed ambiguity inventory")
    check(baseline["paths"].items() <= plan["paths"].items() and
          baseline["active"].items() <= plan["active"].items(), "previous path changed")
    if Path("/private").is_dir():
        with Path("/private/witness.json").open("x") as out:
            json.dump(proofs, out, indent=2)
        with Path("/private/all.json").open("x") as out:
            json.dump(detail, out, indent=2)
    plan["proofs"] = proofs
    return plan, dict(outcomes=outcomes, witnessed=len(proofs), paths=len(plan["paths"]),
                      selectors=len(plan["active"]), prior=len(baseline["paths"]),
                      fields=sum(len(values) for _,values in plan["active"].values()))


def main():
    table = tomllib.loads(Path("/before/device.toml").read_text())
    text = Path("/divider.pnl").read_text()
    profiles, locate = gaps.install()
    learn.extend(profiles)
    baseline, _ = paths.analyze(table, text, profiles, locate, True)
    mixed = sys.argv[1] == "mixed"
    plan, report = extend(table, text, profiles, locate, baseline, mixed=mixed)
    check(report["witnessed"] == (2 if mixed else 3), "original witness count")
    print(json.dumps(report, indent=2))
    if not mixed:
        paths.emit(table, plan)


if __name__ == "__main__":
    main()
