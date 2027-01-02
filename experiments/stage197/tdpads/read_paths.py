"""Decode selected pad branches without using the route report as a selector oracle."""
import json
from pathlib import Path
import tomllib

from branches import modify, shift
from fanout import flip
from frames import check
from measured import conductors, END, identity, PINS, SOURCE, topology
from pads import load
from pins import at, changes
from port_map import GROUPS, load_codes, pad_only, SAMPLES, TRUNK
from projection import frames
from readback import reject
from trees import connect, endpoints, track


def decode(image, codes):
    result = set()
    for name, group in codes.items():
        states = {at(image, p) ^ value for p, value in group.items()}
        check(len(states) == 1, "pad route code")
        if 1 in states:
            check(name != "entry", "reset input")
            result.add(name)
    return result


def links(folder):
    report = json.loads((folder/"report.json").read_bytes())
    check(report["implementation"] == "native" and report["board"] == "not_run"
          and report["timing"] == "not_verified", "delivery scope")
    data = report["device_bindings"]
    wires = data["wires"]
    switches = {(s["from"],s["index"]):s for s in data["switches"]}
    circuit = json.loads((folder/"circuit.json").read_bytes())["cells"]
    layout = json.loads((folder/"layout.json").read_bytes())
    placed = {c["name"]: data["sites"][slot] for c,slot in zip(circuit,layout["sites"],strict=True)}
    actual = {}
    for net, route in layout["routes"].items():
        for start, ident in route:
            edge = switches[start,ident]
            label = edge["name"]
            check(not edge["invert"] and label not in actual, "duplicated or reversed hop")
            actual[label] = (int(net),wires[start],wires[edge["to"]])
    check(len(actual) == report["switches"], "hop count")
    return report, circuit, placed, actual


def verify_signals(folder, prior, decoded, rail):
    report, cells, placed, observed = links(folder)
    _, fixed, reference, _ = links(Path("/prior/base/delivery"))
    _, _, _, old = links(prior)
    check(cells == fixed and placed.keys() == reference.keys(), "changed counter")
    for name, site in placed.items():
        check(site["name"] == reference[name]["name"], "state moved")
    names = {c["name"]:c for c in cells}
    ff = names["pad"]
    check(ff["kind"] == "adff_high_0_ce_high" and names["led"]["inputs"]["I"] == ff["outputs"]["Q"]
          and placed["pad"]["name"] == "P23" and placed["led"]["pad"] == "23", "output mapping")
    check(placed["pad"]["pins"] == {PINS[k]:v for k,v in END.items()} | {"stored":"led"}, "pad terminals")
    actual = {k:v for k,v in observed.items() if k.startswith("p23_")}
    clocks = {k:v for k,v in observed.items() if k.startswith("spine")}
    wanted = {"spine"+str(i) for i in {rail,0 if "clk" in decoded else 3}}
    check(clocks.keys() == wanted, "last clock user")
    def unaffected(routes):
        return {k:v for k,v in routes.items() if not k.startswith(("p23_","spine"))}
    check(unaffected(observed) == unaffected(old), "lost prior branch")
    ids = {"d":"D","ce":"EN","rst":"ARST","clk":"CLK"}
    for k, driver in {"d":"invert","ce":"terminal","rst":"xumi$sys$release[1]","clk":"clk"}.items():
        cell, = [c for c in cells if (placed[c["name"]]["name"] if k in ("d","ce") else c["name"]) == driver]
        net, = cell["outputs"].values()
        check(ff["inputs"][ids[k]] == net, "wrong pad driver")
        alt = k in decoded
        path = conductors(k,alt)
        if k == "clk":
            path[0] = "spine0" if alt else "spine3"
            check(clocks[path[0]] == (net, "source",path[0]), "spine owner")
        elif k == "rst":
            check(all((net,a,b) in old.values() and (net,a,b) in observed.values()
                      for a,b in zip(TRUNK,TRUNK[1:])), "reset trunk")
            check(actual.pop("p23_reset_entry") == (net, path[0], path[1]), "reset tap")
            path = path[1:]
        else:
            path[0] = SOURCE[k]
        for index,(a,b) in enumerate(zip(path,path[1:])):
            check(actual.pop(f"p23_{k}_{int(alt)}_{index}") == (net,a,b), "branch ownership")
    check(not actual, "unclaimed switch")
    return report["data_sha256"],len(observed),len(observed)-len(clocks)-len(unaffected(old))


def positions(table):
    return set(table["modes"]["ten"]["nodes"][0]["offsets"]) | {
        w["bit"] for s in table["sites"]+table["switches"] for w in s.get("writes", [])}


def audit(report):
    topology(report)
    codes = load_codes()
    before = tomllib.loads(Path("/before/device.toml").read_text())
    held = positions(before)
    points = set().union(*codes.values())
    earlier = positions(tomllib.loads(Path("/earlier.toml").read_text()))
    check(len(earlier)==3139 and earlier < held and len(held)==3165 and len(points)==42
          and points.isdisjoint(held), "position inventory")
    addresses = held | points
    revision = Path("/native/revision.txt").read_text().strip()
    check(Path("/prior/revision.txt").read_text().strip() == revision, "baseline program")
    report.update(revision=revision, paths={}, absolute=len(addresses), board="not_run",timing="not_verified")
    for name, (rail, wanted, amount) in SAMPLES.items():
        status = report["paths"][name] = {}
        plan = Path("/original" if rail else "/cores").read_text()
        for key in wanted:
            if key=="clk":
                plan = shift(plan) if rail else pad_only(plan)
            else:
                plan = modify(plan,key)
        actual = load(Path("/samples",name),plan,())
        folder = Path("/native",name,"delivery")
        raw = (folder/"image.bit").read_bytes()
        image = frames(raw)
        decoded = decode(image,codes)
        status["decoded"] = sorted(decoded)
        check(decode(actual,codes) == decoded == set(wanted), "branch comparison")
        for key in GROUPS:
            identity(plan,key,key in decoded)
        rows,terms,_ = endpoints(plan,True)
        paths = connect(rows,terms)
        check(len(paths) == 15 and all(track(p)==str(rail) for t,p in paths.items() if ".pad[" not in t),
              "other clock users")
        errors = sum(at(image,p)!=at(actual,p) for p in addresses)
        status["different"] = errors
        check(errors == 0, "absolute comparison")
        check(sum(int.from_bytes(field,"big").bit_count() for field in image)
              == sum(at(image,p) for p in addresses), "unmapped position")
        prior_plan = Path("/prior", "base" if rail else "clock", "delivery")
        prior = frames((prior_plan/"image.bit").read_bytes())
        delta = changes(image,prior)
        delta -= points
        expected = set()
        if not rail:
            offsets = before["modes"]["ten"]["nodes"][0]["offsets"]
            expected.update((offsets[0],offsets[3]))  # prior clock probe used KEY=0
        if "clk" in decoded:
            entry = "spine0" if rail else "spine3"
            link, = [s for s in before["switches"] if s["name"] == entry]
            expected.update(w["bit"] for w in link["writes"])
        check(delta == expected,"prior image")
        earlier_image = frames(Path("/old",name,"delivery/image.bit").read_bytes())
        check(changes(image,earlier_image) <= held-earlier, "unrelated upstream edit")
        # Compare identical logic with the earlier graph; the clock-only
        # reference differs by a comparison value, not by a new gate.
        identity_key, switches, active = verify_signals(folder, prior_plan, decoded, rail)
        if name == "base":
            package, first, base, source = identity_key, raw, image, actual
            for key in codes:
                report["rejected"].append(reject("pad route code", decode, flip(raw,min(codes[key])), codes))
        check(identity_key == package, "edited device")
        move = changes(image,base)
        status.update(changes=len(move), switches=switches, pad_hops=active, frames=len(actual))
        if name == "all":
            last = image
        if name == "zero":
            spine, = [s for s in before["switches"] if s["name"] == "spine3"]
            released = {w["bit"] for w in spine["writes"]}
            check(len(released)==5 and all(at(last,p)==1 and at(image,p)==0 for p in released),
                  "last-user release")
            check(changes(last,image) == released | codes["clk"].keys(), "clock release footprint")
            zero = image
        if name == "together":
            check(changes(zero,image) == set().union(*(codes[k] for k in GROUPS[:3])), "three data branches")
        check(move == changes(actual,source) and len(move)==amount,"frame delta")
        if name == "restore":
            check(raw == first,"restore")
    report["restored"] = True


if __name__ == "__main__":
    output = {}
    try:
        audit(output)
    finally:
        print(json.dumps(output,indent=2))
