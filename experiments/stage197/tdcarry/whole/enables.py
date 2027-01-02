"""Recover and cross-check the complete tied-high register-enable controls."""
import json
from pathlib import Path
import re
import sys

import check as reference
import feedback
from frames import check, parse
from pins import at, changes
from predict import predictor
from prior import CASES
from readback import reject
from scope import active, claim, footprint, load


def controls(locate, graph):
    """Only translated calibration, no target image or layout."""
    base = locate("x1y56z0")[0]
    training = json.loads(Path("/controls.json").read_bytes())
    constants = json.loads(Path("/constants.json").read_bytes())
    for z, fields in constants.items():
        ce = fields["CEMUX"]
        check(training[z][3][0] in ce["positions"], "missing polarity")
        check(len(ce["positions"]) == (3 if int(z)<2 else 2), "word width")
        check(len(set(map(tuple,ce["codes"].values()))) == 3, "mode collision")
    selected = {}
    roles = {}
    requested = []
    for site in graph["sites"]:
        if site["mode"] not in ("clear", "load", "raw"):
            continue
        name, = site["resources"]
        x,y,z,lane = re.fullmatch(r"x(\d+)y(\d+)z([0-3])q([01])", name).groups()
        check((int(x),int(y)) == (site["x"],site["y"]), "site coordinates")
        check("enable" not in graph["modes"][site["mode"]], "not constant enable")
        shift = locate(f"x{x}y{y}z0")[0] - base
        fields = constants[z]["CEMUX"]
        points = [p+shift for p in fields["positions"]]
        code = dict(zip(points, fields["codes"]["1"], strict=True))
        owner = f"x{x}y{y}z{z}"
        check(selected.setdefault(owner,code) == code, "control collision")
        roles[owner] = training[z][3][0] + shift
        requested.append((site["name"], owner))
    check(len(requested) == 49 and len(selected) == 14, "control inventory")
    groups = claim(selected.items())
    return groups, set(roles.values()), dict(requested)


def readback(actual, expected):
    check(actual.keys() == expected.keys(), "missing station")
    for owner, settings in expected.items():
        check(actual[owner].keys() == settings.keys(), "missing or moved address")
        check(actual[owner] == settings, "wrong enable level")


def verify(graph, owner, groups, text, init, root):
    _, regs = feedback.states(feedback.netlist(text), "count", "xumi$sys$release", init)
    actual = {f"x{x}y{y}z{z}q{lane}" for cell,lane,_ in regs.values() for x,y,z in [cell.xyz]}
    layout = json.loads((root/"layout.json").read_bytes())
    coming = {s["resources"][0]:owner[s["name"]] for n in layout["sites"]
              if (s := graph["sites"][n])["name"] in owner}
    check(len(coming) == 26 and coming.keys() == actual and set(coming.values()) == groups.keys(), "site usage")


def audit():
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    graph = load("/combined.toml")
    previous = footprint(graph)
    groups, polarities, owner = controls(locate, graph)
    enabled = {p:v for fields in groups.values() for p,v in fields.items()}
    report = dict(revision=Path("/revision.txt").read_text().strip(), previous=len(previous),
                  controls=len(groups), positions=len(enabled), high=sum(enabled.values()),
                  polarity=len(polarities), overlap=len(previous & enabled.keys()), cases={})
    for case, (key, init, _, _) in CASES.items():
        root = Path("/"+case)
        verify(graph, owner, groups, (root/"check.pnl").read_text(), init, root)
        td = parse((root/"design.bit").read_bytes(), "yadan_blink")
        native, written = active(graph, root, key)
        observed = {s:{p:at(td,p) for p in row} for s,row in groups.items()}
        readback(observed, groups)
        check(all(written.get(p,v) == v for p,v in enabled.items()), "opposed existing enable")
        missing = changes(td,native)
        report["cases"][case] = dict(polarity=len(polarities & missing),
                additional=len(missing.intersection(enabled)-polarities), outside=len(missing-enabled.keys()))
        if case == "base":
            aliases = sorted(groups)
            a,b = aliases[:2]
            p = min(groups[a])
            swapped = dict(observed)
            swapped[a],swapped[b] = observed[b],observed[a]
            wrong = observed | {a:observed[a] | {p:1-observed[a][p]}}
            report["faults"] = [reject("missing station", readback, {k:v for k,v in observed.items() if k != a}, groups),
                                reject("missing or moved address", readback, swapped, groups),
                                reject("wrong enable level", readback, wrong, groups),
                                reject("opposite claims", claim, [("control", groups[a]), ("other", wrong[a])])]
            readback(observed, groups)
            first = missing
            report["unused"] = {}
            for policy in ("pullup", "none", "pulldown", "keeper", "restore"):
                variant = parse(Path("/unused", policy+".bit").read_bytes(), "yadan_blink")
                changed = changes(td,variant)
                report["unused"][policy] = dict(changed=len(changed), among_missing=len(missing & changed),
                        overlapping_enable=len(enabled.keys() & changed), overlapping_original=len(previous & changed))
        check(missing == first, "unexpected residual change")
    report.update(board="not_run", timing="not_verified", restored=True)
    print(json.dumps(report, indent=2))


def prepare():
    """Re-evaluate independently from the calibration and station graph only."""
    locate = predictor(reference.pads(Path("/package/td.log").read_text(errors="replace")))
    graph = load("/combined.toml")
    groups, _, owner = controls(locate, graph)
    fields = {site:sorted(groups[group].items()) for site, group in owner.items()}
    points = {p for row in fields.values() for p,_ in row}
    check(len(points) == 38 and points.isdisjoint(footprint(graph)), "enable overlap")
    with Path("/new/extra.json").open("x") as out:
        json.dump(fields, out)
    print(json.dumps(dict(physical_bits=len(points), groups=len(groups), site_choices=len(fields))))


if __name__ == "__main__":
    {"audit":audit, "prepare":prepare}[sys.argv[1]]()
