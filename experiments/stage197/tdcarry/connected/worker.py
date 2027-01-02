"""Combine only declared fragments and audit the actual selected routes."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tomllib

from frames import Difference, check, parse
from literal import declaration
from prepare import PINS, Q
from whole import CASES, REVISION, bitmap, index, match_bindings, positions, projection, separate


def load(path):
    return tomllib.loads(Path(path).read_text())


def store(name, text):
    with Path("/data", name).open("x") as out:
        out.write(text)


def require_same(left, right):
    check(left == right, "different owner or value")


def reconcile(ties, modes, common):
    # Both inputs are unconditional writes whenever this exact site is selected.
    def collect(entries):
        result = {}
        for name, bit, value in entries:
            if bit in common:
                check(bit not in result, "ambiguous site")
                result[bit] = (name, value)
        check(result.keys() == common, "missing shared bit")
        return result

    left = collect((s["name"], w["bit"], w["value"])
                   for s in ties["sites"] for w in s.get("writes", []))
    right = collect((name, bit, value) for name, pairs in modes.items() for bit, value in pairs)
    require_same(left, right)
    check(len(common) == 18 and all(sum(name == owner for name, _ in left.values()) == 6
                                    for owner in ("segment1", "segment3", "segment5")), "shared sites")
    for bit, (name, value) in left.items():
        for source in (left, right):
            damaged = source.copy()
            damaged[bit] = (name, not value)
            try:
                require_same(damaged if source is left else left, damaged if source is right else right)
            except Difference:
                continue
            raise Difference("accepted contradictory write")
        moved = right.copy()
        moved[bit] = ("segment0", value)
        try:
            require_same(left, moved)
        except Difference:
            continue
        raise Difference("accepted wrong trigger")


def merge():
    original = load("/original.toml")
    pads = load("/pads/device.toml")
    ties = load("/ties.toml")
    union = load("/union.toml")
    rows = original["modes"]["ten"]["nodes"][0]["offsets"]
    existing = positions(original["sites"] + original["switches"]) | set(rows)
    graph = deepcopy(pads)
    count = len(original["switches"])
    for model in pads, ties, union:
        check(model["switches"][:count] == original["switches"], "base edges")
        check(model["modes"] == original["modes"] and not model["ones"], "base modes")
    reset, output = pads["switches"][count:count+35], pads["switches"][count+35:]
    extra = ties["switches"][count:]
    hops = union["switches"][count:]
    groups = dict(data=positions(hops), original=existing, reset=positions(reset), output=positions(output),
                  ties=(positions(ties["sites"])-existing) | positions(extra))
    modes = json.loads(Path("/extra.json").read_bytes())
    groups["modes"] = {bit for pairs in modes.values() for bit, _ in pairs}
    check(len(modes) == 13 and sum(map(len, modes.values())) == 75, "mode owners")
    common = groups["modes"] & groups["ties"]
    reconcile(ties, modes, common)
    groups["modes"] -= common
    sizes = {k:len(v) for k,v in groups.items()}
    check(sizes == dict(original=2927, reset=238, output=42, ties=386, data=440, modes=57), "group sizes")
    separate(groups)
    check(all(edge["name"].startswith("hop_union_") for edge in hops), "data path")
    graph["switches"].extend(extra + hops)
    check(original["pools"].items() <= union["pools"].items(), "resource pools")
    graph["pools"] = union["pools"]
    for base, site, shifted in zip(original["sites"], graph["sites"], union["sites"], strict=True):
        check(dict(shifted, pins=base["pins"]) == base, "non-routing change")
        for pin, wire in shifted["pins"].items():
            if wire != base["pins"][pin]:
                check(site["pins"][pin] == base["pins"][pin], "routing collision")
                site["pins"][pin] = wire
    for field in "wires", "resources":
        for model in ties, union:
            additions = [x for x in model[field] if x not in original[field]]
            check(set(additions).isdisjoint(graph[field]), "shared declaration")
            graph[field].extend(additions)
    for base, site, tie in zip(original["sites"], graph["sites"], ties["sites"], strict=True):
        check(base["name"] == site["name"] == tie["name"], "site identity")
        check(site.get("writes") == base.get("writes"), "pad changed settings")
        for key, value in tie.items():
            if value == base.get(key):
                continue
            if key == "pins":
                for pin, wire in value.items():
                    if wire != base[key][pin]:
                        check(site[key][pin] == base[key][pin], "pin collision")
                        site[key][pin] = wire
            else:
                check(site.get(key) == base.get(key), "site collision")
                if key == "writes":
                    check(all(w in value for w in base[key]), "removed write")
                    check(all(w in base[key] or w["bit"] in groups["ties"] for w in value), "owner")
                site[key] = value
    graph["sites"] = [s for s in graph["sites"] if s.get("pad") not in Q.values()]
    graph["resources"] = [r for r in graph["resources"] if r not in Q.values()]
    check({s["name"]:s["pad"] for s in graph["sites"] if "pad" in s} == PINS, "pads")
    sites = index(graph["sites"])
    for owner, pairs in modes.items():
        for bit, value in pairs:
            check(value in (0, 1), "mode value")
            if bit not in common:
                sites[owner]["writes"].append(dict(bit=bit, value=bool(value)))
    graph["revision"] = "connected-3"
    store("device.toml", declaration(graph))
    for name in ("base", "all", "restore"):
        board = json.loads(Path("/pads", name+".json").read_bytes())
        check(board["pins"] == PINS | Q, "pins")
        board["pins"] = PINS
        store(name+".json", json.dumps(board))
    bit = extra[0]["writes"][0]
    index(graph["sites"])["segment0"]["writes"].append(dict(bit=bit["bit"], value=not bit["value"]))
    store("conflict.toml", declaration(graph))
    print(json.dumps(sizes))


def read(root, name):
    return json.loads((root/(name+".json")).read_bytes())


def actual(root, graph, key):
    report = read(root, "report")
    check(report["pins"] == PINS and report["implementation"] == "native", "producer")
    bindings = report["device_bindings"]
    edges = match_bindings(graph, bindings)
    layout = read(root, "layout")
    cells = read(root, "circuit")["cells"]
    selected = [graph["sites"][i] for i in layout["sites"]]
    check(len(cells) == len(selected) == 56, "cell count")
    drivers, sinks, settings = {}, {}, {}

    def set_bits(record):
        for w in record.get("writes", []):
            check(settings.setdefault(w["bit"], w["value"]) == w["value"], "settings collision")

    for site, cell in zip(selected, cells, strict=True):
        set_bits(site)
        mode = bindings["modes"][site["mode"]]
        for pin, net in cell["outputs"].items():
            check(net not in drivers, "driver collision")
            drivers[net] = site["pins"][mode["ports"][pin]]
        for pin, net in cell["inputs"].items():
            sinks.setdefault(net, set()).add(site["pins"][mode["ports"][pin]])
        if site["name"] == "ten":
            rows = graph["modes"]["ten"]["nodes"][0]["offsets"]
            check(cell["params"] == [int(i == key) for i in range(16)], "key")
            settings.update(dict(zip(rows, cell["params"], strict=True)))
    used = set()
    check(set(map(int, layout["routes"])) == drivers.keys(), "driver inventory")
    for net, hops in layout["routes"].items():
        reached = {drivers[int(net)]}
        pending = [edges[tuple(hop)] for hop in hops]
        while pending:
            ready = [s for s in pending if s["from"] in reached]
            check(ready, "disconnected path")
            for edge in ready:
                check(edge["name"] not in used and edge["name"] not in report["disabled_switches"], "edge")
                reached.add(edge["to"])
                used.add(edge["name"])
                set_bits(edge)
                pending.remove(edge)
        check(sinks.get(int(net), set()) <= reached, "missing receiver")
    check(len(used) == report["switches"], "switch inventory")
    return settings, used, report["data_sha256"]


def audit():
    out = Path("/out")
    graph = load(out/"data/device.toml")
    rows = graph["modes"]["ten"]["nodes"][0]["offsets"]
    scope = positions(graph["sites"] + graph["switches"]) | set(rows)
    check(len(scope) == 4090, "footprint")
    expected = {s["name"] for s in graph["switches"][337:]
                if not (s["name"].startswith("p23_") and "_1_" in s["name"])}
    check(len(expected) == 96, "new routes")
    report = dict(groups=read(out, "inventory"), revision=REVISION, cases={})
    for name, (key, _, _, count) in CASES.items():
        root = out/name/"delivery"
        prior = Path("/prior", name)
        settings, used, identity = actual(root, graph, key)
        check(len(scope - settings.keys()) == (3 if name in ("clock", "both", "one") else 8),
              "unselected clock count")
        check(read(root, "circuit") == read(prior, "circuit"), "circuit changed")
        old = read(prior, "report")["device_bindings"]
        mapping = {(s["from"], s["index"]):s["name"] for s in old["switches"]}
        routes = read(prior, "layout")["routes"]
        previous = {mapping[tuple(h)] for path in routes.values() for h in path}
        check(used == previous | expected, "unexpected path")
        raw = (root/"image.bit").read_bytes()
        native = projection(raw)
        check(native == bitmap(p for p,v in settings.items() if v), "active settings")
        vendor = int.from_bytes(b"".join(parse(Path("/"+name+".bit").read_bytes(), "yadan_blink")), "big")
        check(not ((vendor ^ native) & bitmap(scope)), "window mismatch")
        if name == "base":
            first, initial, package, original = native, vendor, identity, raw
        check(package == identity, "device changed")
        check(native ^ first == vendor ^ initial and (native ^ first).bit_count() == count, "edit")
        report["cases"][name] = dict(changed=count, switches=len(used), added=len(expected),
                                    written=len(settings), missed=(vendor & ~native).bit_count(),
                                    extra=(native & ~vendor).bit_count())
    check(raw == original == (out/"recover/delivery/image.bit").read_bytes(), "restoration")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    {"merge":merge, "audit":audit}[sys.argv[1]]()
