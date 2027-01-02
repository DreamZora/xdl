"""Physical tie-off fields for the registered calibration, independent of target bytes."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import re

from frames import check
from model import toml
from pins import at
from tiles import split
from trees import edges
import feedback
import learn
import gaps

GROUND = (0, 0, "gnd")


def read_sources(text):
    """Derive the expected terminals from cell pins and compare both routed edges."""
    blocks = feedback.netlist(text)
    order = [cell for cell in blocks.values() if cell.attrs.get("MODE") == "RIPPLE"]
    order.sort(key=lambda c: c.xyz)
    check(len(order) == 6, "ripple count")
    endpoints = {}
    for cell in blocks.values():
        x, y, z = cell.xyz
        tile = f"x{x}y{y}"
        for pin, net in cell.pins.items():
            if net != feedback.ZERO:
                continue
            key, lane = re.fullmatch(r"(a|c|d|e|mi)\[([01])\]", pin).groups()
            name = f"{tile}_{key}{2*z + int(lane)}"
            if key == "mi":
                check(cell.pins.get("q[0]") == "xumi$sys$release[0]" and lane == "0", "release pin")
                site = f"{tile}z{z}q0_raw"
            else:
                check(cell in order, "arithmetic tie")
                site = f"segment{order.index(cell)}"
            check(name not in endpoints, "repeated terminal")
            endpoints[name] = (site, f"{tile}.slice[{z}].{pin}")
    check(len(endpoints) == 36 and Counter(k for k, _ in endpoints.values() if k.startswith("segment")) ==
          {f"segment{i}": 6 if i else 5 for i in range(6)}, "endpoint count")
    zero, = [net for net in text.split("\n\tnet ")[1:] if net.startswith(feedback.ZERO+"\n")]
    verify_paths(edges(zero), endpoints)
    return endpoints


def verify_paths(rows, endpoints):
    expected = []
    for name, (_, target) in endpoints.items():
        source = name.split("_")[0]+".gnd"
        node = name.replace("_", ".")
        expected.extend([(source, node), (node, target)])
    check(Counter(expected) == Counter(rows), "constant path")


def inventory(endpoints):
    pending = set(endpoints)
    grounds = {name.split("_")[0]+"_gnd" for name in endpoints}
    linked = Counter()
    with Path("/full.dmp").open() as stream:
        for line in stream:
            label, sep, targets = line.partition(":")
            if not sep:
                continue
            pending.discard(label)
            if label in grounds:
                linked.update(set(targets.split()) & endpoints.keys())
    check(not pending, "unlisted physical input")
    return dict(destinations=len(endpoints), ground_origins=len(grounds), direct_graph_edges=sum(linked.values()))


def choices(profiles, name):
    codes = profiles[name]
    check(GROUND in codes and len(codes) > 1 and
          all(values.keys() == codes[GROUND].keys() for values in codes.values()), "missing codes")
    check(sum(code == codes[GROUND] for code in codes.values()) == 1, "ambiguous ground")
    return codes


def calibration():
    profiles, locate = gaps.install()
    learn.extend(profiles)
    if Path("/e7.json").exists():
        extra = json.loads(Path("/e7.json").read_bytes())
        check("e7" not in profiles and len(extra) == 9, "E7 scope")
        contacts = profiles["e7"] = {}
        for name, offset, rows in extra:
            check(name == "e7" and len(rows) == 2, "E7 source count")
            for key, value in rows:
                code = contacts.setdefault(tuple(key), {})
                check(offset not in code and value in (0, 1), "E7 row")
                code[offset] = value
        check(len(choices(profiles, "e7")) == 2, "incomplete E7")
    return profiles, locate


def fields(endpoints, profiles, locate):
    result = {}
    occupied = set()
    for name in endpoints:
        x, y, local = split(name)
        if local == "e7" and local not in profiles:
            continue
        code = choices(profiles, local)[GROUND]
        base = locate(f"x{x}y{y}z0")[0]
        values = {base+offset:bit for offset,bit in code.items()}
        check(occupied.isdisjoint(values), "duplicate field")
        occupied.update(values)
        result[name] = values
    return result


def decode(image, endpoints, profiles, locate):
    values = {}
    for name in endpoints:
        x, y, local = split(name)
        if local == "e7" and local not in profiles:
            continue
        options = choices(profiles, local)
        source = locate(f"x{x}y{y}z0")[0]
        code = {p:at(image,source+p) for p in next(iter(options.values()))}
        found = [key for key, pattern in options.items() if code == pattern]
        check(found == [GROUND], "not a ground selector")
        values.update({source+p:v for p,v in code.items()})
    return values


def occupied(table):
    used = {w["bit"] for s in table["sites"]+table["switches"] for w in s.get("writes", [])}
    for site in table["sites"]:
        if "base" in site:
            for n in table["modes"][site["mode"]]["nodes"]:
                used.update(site["base"]+offset for offset in n.get("offsets", []))
    return used


def attach(table, endpoints, values):
    """Apply only the pin-specific additions to a pre-existing compatible graph."""
    prior = occupied(table)
    sites = {site["name"]: site for site in table["sites"]}
    mi, = [name for name in values if split(name)[2].startswith("mi")]
    check(table["modes"][sites["gnd"]["mode"]]["truth"] == "0", "source truth")
    for name, fields in values.items():
        site = sites[endpoints[name][0]]
        check((site["x"], site["y"]) == split(name)[:2] and prior.isdisjoint(fields), "site or bit overlap")
        writes = [dict(bit=k, value=bool(v)) for k, v in sorted(fields.items())]
        if name == mi:
            check(site["pins"]["data"] == "zero" and sites["gnd"]["pins"]["p"] == "zero", "wrong source")
            site["pins"]["data"] = mi
            sites["gnd"].update(x=site["x"], y=site["y"])
            table["wires"].append(mi)
            table["switches"].append({"name":"tie_release", "from":"zero", "to":mi, "writes":writes})
        else:
            check(table["modes"][site["mode"]]["role"] == "adder" and
                  table["modes"][site["mode"]].get("b") is None, "not a single operand segment")
            resource = "tie_"+name
            check(name not in table["wires"] and resource not in table["resources"], "occupied terminal")
            site["resources"].append(resource)
            table["resources"].append(resource)
            site["writes"].extend(writes)


def emit(table, endpoints, values):
    def save(label, device):
        with Path("/out", label+".toml").open("x") as stream:
            for key, value in device.items():
                print(key+"="+toml(value), file=stream)

    check(len(occupied(table)) == 2927, "prior scope")
    attach(table, endpoints, values)
    table["revision"] += "-tie36" if len(values) == 36 else "-tie"
    save("device", table)
    broken = deepcopy(table)
    check(broken["switches"].pop()["name"] == "tie_release", "release source")
    save("open", broken)
    broken = deepcopy(table)
    site, = [s for s in broken["sites"] if s["name"] == "segment0"]
    existing = site["writes"][0]
    broken["switches"][-1]["writes"].append(dict(bit=existing["bit"], value=not existing["value"]))
    save("conflict", broken)
    broken = deepcopy(table)
    pin = next(n for n in values if endpoints[n][0] == "segment0")
    missing = next(p for p,v in values[pin].items() if not v)
    site, = [s for s in broken["sites"] if s["name"] == "segment0"]
    site["writes"] = [w for w in site["writes"] if w["bit"] != missing]
    save("omission", broken)
