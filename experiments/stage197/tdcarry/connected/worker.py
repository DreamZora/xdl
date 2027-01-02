"""Combine only declared fragments and audit the actual selected routes."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tomllib

import boundary
from frames import Difference, check, parse
from literal import declaration
from prepare import PINS, Q
from whole import (CASES, FRAMES, HEAD, PACKET, PAYLOAD_BITS, bitmap, check_image, flip,
                   index, match_bindings, positions, projection, reject, separate)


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


def split_low(graph, original, helper):
    # Preserve the extra data routes and tie resources of the merged first stage.
    before = index(original["sites"])["segment0"]
    first = index(graph["sites"])["segment0"]
    source = index(helper["sites"])
    low = source["helper"]
    short = source["segment0"]
    check(before["resources"] == short["resources"] + low["resources"], "split resources")
    check(dict(short["pins"], sum0=low["pins"]["f"]) == before["pins"], "split pins")
    check(len(low["writes"]) == 16 and
          sorted(short["writes"] + low["writes"], key=lambda w: w["bit"]) ==
          sorted(before["writes"], key=lambda w: w["bit"]), "split table")
    first["pins"].pop("sum0")
    first["resources"].remove("helper")
    first["writes"] = [w for w in first["writes"] if w not in low["writes"]]
    graph["sites"].append(low)
    for name in ("segment0", "helper"):
        graph["modes"][name] = helper["modes"][name]


def selection_fields():
    controls = read(Path("/"), "controls")
    fx = read(Path("/"), "fx")
    check(len(controls) == 20 and len(fx) == 3 and controls.keys().isdisjoint(fx), "switch owners")
    levels = {}
    for pairs in (controls | fx).values():
        for p,v in pairs:
            check(v in (0,1) and levels.setdefault(p,v) == v, "switch disagreement")
    check(len(levels) == 29 and sum(levels.values()) == 8, "selection codes")
    return controls, fx, levels


def clock_ingress(graph):
    fields = read(Path("/"), "ingress")
    switches = index(graph["switches"])
    destinations = {}
    for name, ((bit, value),) in fields.items():
        edge = switches[name]
        target = edge["to"]
        check(value == 1 and destinations.setdefault(target, bit) == bit, "track disagreement")
    check(len(fields) == 12 and len(destinations) == len(set(destinations.values())) == 6,
          "ingress ownership")
    for target in destinations:
        incoming = {s["name"] for s in graph["switches"] if s["to"] == target}
        check(len(incoming) == 2 and incoming <= fields.keys(), "ingress alternatives")
    return fields, set(destinations.values())


def terminal_fields():
    fields = read(Path("/"), "terminal")
    check(len(fields) == 14 and all(len(pairs) == 1 and pairs[0][1] == 1 for pairs in fields.values()),
          "terminal selections")
    points = {p for pairs in fields.values() for p,v in pairs}
    check(len(points) == 14, "terminal overlap")
    return fields, points


def pad_reset(graph):
    fields = read(Path("/"), "reset")
    direct = "p23_rst_0_0"
    indirect = "p23_rst_1_1"
    target = index(graph["sites"])["P23"]["pins"]["clear"]
    incoming = {s["name"] for s in graph["switches"] if s["to"] == target}
    check(fields.keys() == incoming == {direct, indirect}, "reset inputs")
    check(fields[direct] == fields[indirect] and len(fields[direct]) == 1 and
          fields[direct][0][1] == 1, "reset common write")
    return fields.keys(), fields[direct][0][0]


def complete_enables(enable):
    extension = read(Path("/"), "extension")
    check(len(extension) == 16 and extension.keys() <= enable.keys(), "L enable owners")
    # Group by the original two-bit field. All four alternatives in each
    # physical group must gain the very same third setting.
    mapping = {}
    for owner, ((bit, value),) in extension.items():
        old = frozenset(p for p,v in enable[owner])
        check(len(old) == 2 and value == 1 and mapping.setdefault(old, bit) == bit, "L field")
    check(len(mapping) == len(set(mapping.values())) == 4, "L field aliases")
    for old in mapping:
        owners = {name for name,pairs in enable.items() if frozenset(p for p,v in pairs) == old}
        check(len(owners) == 4 and owners <= extension.keys(), "incomplete L alternatives")
    return extension, set(mapping.values())


def unused_group(led):
    fields = read(Path("/"), "unused")
    check(fields["pins"] == PINS and len(fields["none"]) == len(fields["keeper"]) == 63, "unused pins")
    members = [dict(site="led", **led["writes"][0])]
    for bit in fields["none"] + fields["keeper"]:
        members.append(dict(resource="idle_pad_set", bit=bit, value=False))
    return dict(name="unused_pullup", triggers=["led"], members=members)


def merge():
    original = load("/original.toml")
    pads = load("/pads/device.toml")
    ties = load("/ties.toml")
    union = load("/union.toml")
    helper = load("/helper.toml")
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
    groups["ties"] -= common
    check(helper["switches"][:count] == original["switches"], "helper base")
    aux = helper["switches"][count:]
    groups["low"] = positions(aux)
    taps = read(Path("/"), "taps")
    check(taps.keys() == {"segment1", "segment3", "segment5"} and
          all(len(group) == 1 and group[0][1] == 1 for group in taps.values()), "E7 sites")
    groups["taps"] = {pair[0] for group in taps.values() for pair in group}
    enable = read(Path("/"), "enable")
    fields = {frozenset(bit for bit, _ in pairs) for pairs in enable.values()}
    check(len(enable) == 49 and len(fields) == 14, "enable groups")
    check(all(value == 1 for pairs in enable.values() for _, value in pairs), "enable polarity")
    groups["enable"] = separate(dict(enumerate(fields)))
    controls, fx, _ = selection_fields()
    ingress, groups["ingress"] = clock_ingress(graph)
    groups["controls"] = {p for pairs in controls.values() for p,v in pairs}
    groups["fx"] = {p for pairs in fx.values() for p,v in pairs}
    policy = unused_group(index(graph["sites"])["led"])
    groups["unused"] = {w["bit"] for w in policy["members"] if "resource" in w}
    fixed, pad, _ = boundary.calibrated()
    groups["inputs"] = {p for pairs in fixed["sites"].values() for p,v in pairs}
    groups["global_clock"] = {p for pairs in fixed["switches"].values() for p,v in pairs}
    groups["persistence"] = {p for p,v in fixed["config"]}
    groups["output_control"] = {p for pairs in pad.values() for p,v in pairs}
    terminals, groups["terminals"] = terminal_fields()
    alternatives, shared = pad_reset(graph)
    groups["reset_input"] = {shared}
    extension, groups["enable_extra"] = complete_enables(enable)
    sizes = {k:len(v) for k,v in groups.items()}
    check(sizes == dict(original=2927, reset=238, output=42, ties=368, data=482, taps=3,
                        modes=75, low=32, enable=38, controls=26, fx=3, unused=126, ingress=6,
                        inputs=4, global_clock=4, persistence=2, output_control=10, terminals=14, reset_input=1, enable_extra=4), "group sizes")
    separate(groups)
    check(all(edge["name"].startswith("hop_union_") for edge in hops), "data path")
    graph["switches"].extend(extra + hops + aux)
    check(original["pools"].items() <= union["pools"].items(), "resource pools")
    graph["pools"] = union["pools"]
    for base, site, shifted in zip(original["sites"], graph["sites"], union["sites"], strict=True):
        check(dict(shifted, pins=base["pins"]) == base, "non-routing change")
        for pin, wire in shifted["pins"].items():
            if wire != base["pins"][pin]:
                check(site["pins"][pin] == base["pins"][pin], "routing collision")
                site["pins"][pin] = wire
    for field in "wires", "resources":
        for model in ties, union, helper:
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
                    check(all(w in base[key] or w["bit"] in groups["ties"] | common for w in value), "owner")
                site[key] = value
    graph["sites"] = [s for s in graph["sites"] if s.get("pad") not in Q.values()]
    graph["resources"] = [r for r in graph["resources"] if r not in Q.values()]
    check({s["name"]:s["pad"] for s in graph["sites"] if "pad" in s} == PINS, "pads")
    split_low(graph, original, helper)
    sites = index(graph["sites"])
    for site in sites.values():
        if "writes" in site:
            site["writes"] = [w for w in site["writes"] if w["bit"] not in common]
    for owner, pairs in modes.items():
        for bit, value in pairs:
            check(value in (0, 1), "mode value")
            sites[owner]["writes"].append(dict(bit=bit, value=bool(value)))
    for owner, ((bit, value),) in taps.items():
        sites[owner]["writes"].append(dict(bit=bit, value=bool(value)))
    for owner, pairs in enable.items():
        sites[owner]["writes"].extend(dict(bit=p, value=bool(v)) for p,v in pairs)
    switches = index(graph["switches"])
    for owner, pairs in (controls | fx | ingress).items():
        switches[owner]["writes"].extend(dict(bit=p, value=bool(v)) for p,v in pairs)
    graph["requires"].append("groups")
    graph["resources"].append("idle_pad_set")
    graph["groups"] = [policy]
    boundary.connect(graph)
    for owner, ((bit, value),) in terminals.items():
        switches[owner]["writes"].append(dict(bit=bit, value=bool(value)))
    for owner in alternatives:
        switches[owner]["writes"].append(dict(bit=shared, value=True))
    for owner, ((bit, value),) in extension.items():
        sites[owner]["writes"].append(dict(bit=bit, value=bool(value)))
    graph["revision"] = "connected-13"
    store("device.toml", declaration(graph))
    for name in ("base", "all", "restore", "rst"):
        board = json.loads(Path("/pads", name+".json").read_bytes())
        check(board["pins"] == PINS | Q, "pins")
        board["pins"] = PINS
        store(name+".json", json.dumps(board))
        if name == "base":
            board["disabled_switches"].append("global_mux")
            store("cut.json", json.dumps(board))
    sites["led"]["writes"].append(dict(bit=policy["members"][1]["bit"], value=True))
    store("pad_conflict.toml", declaration(graph))
    sites["led"]["writes"].pop()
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
    check(len(cells) == len(selected) == 57, "cell count")
    drivers, sinks, settings = {}, {}, {}

    def set_bits(record):
        for w in record.get("writes", []):
            check(settings.setdefault(w["bit"], w["value"]) == w["value"], "settings collision")

    check({s["name"]:s["pad"] for s in selected if "pad" in s} == PINS, "active pads")
    policy = unused_group(index(selected)["led"])
    fixed, _, _ = boundary.calibrated()
    keep = boundary.persistence(index(selected)["clk"], fixed["config"])
    check(bindings["groups"] == graph["groups"] == [policy, keep], "pad policies")
    set_bits(dict(writes=keep["members"]))
    set_bits(dict(writes=policy["members"]))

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
    check(boundary.scoped(graph, selected, used).items() <= settings.items(), "boundary writes")
    return settings, used, report["data_sha256"]


def independent_requirements():
    # Count shared addresses once in the graph but retain both original obligations.
    base = load("/original.toml")
    ties = load("/ties.toml")
    original = positions(base["sites"] + base["switches"])
    added = ties["sites"] + ties["switches"][len(base["switches"]):]
    constants = {w["bit"]:w["value"] for s in added for w in s.get("writes", [])
                 if w["bit"] not in original}
    modes = {p:v for group in read(Path("/"), "extra").values() for p,v in group}
    check(len(constants) == 386 and len(modes) == 75 and len(constants.keys() & modes.keys()) == 18,
          "independent calibration coverage")
    return constants, modes


def frame_records(reference):
    # parse() already verified TD record boundaries, lengths, CRCs and trailer.
    # Skip the two prologue blocks, sync and nine commands, not any main frames.
    body = reference.partition(b"\n\n")[2]
    offset = 0
    for _ in range(12):
        offset += 2 + int.from_bytes(body[offset:offset+2], "big") // 8
    records = body[offset:offset+len(HEAD)+FRAMES*PACKET]
    check(records.startswith(HEAD), "main frame boundary")
    return records


def corruptions(raw, native, scope, extra):
    unused = next(p for p in range(PAYLOAD_BITS) if p not in scope)
    footprint = bitmap(scope)
    tests = [reject("unowned set bit", check_image, projection(flip(raw, unused)), native, footprint)]
    for p in sorted(extra):
        tests.append(reject("wrong field value", check_image, projection(flip(raw, p)), native, footprint))
    return tests


def audit():
    out = Path("/out")
    graph = load(out/"data/device.toml")
    rows = graph["modes"]["ten"]["nodes"][0]["offsets"]
    scope = positions(graph["sites"] + graph["switches"]) | set(rows)
    scope.update(w["bit"] for group in graph["groups"] for w in group["members"])
    controls, fx, levels = selection_fields()
    switch_delta = bitmap(p for p,v in levels.items() if v)
    ingress, m_bits = clock_ingress(graph)
    fixed, pad, boundary_bits = boundary.calibrated()
    terminals, terminal_bits = terminal_fields()
    alternatives, shared = pad_reset(graph)
    check(len(scope) == 4405, "footprint")
    before = load("/before.toml")
    taps = {p for group in read(Path("/"), "taps").values() for p,v in group}
    enable = read(Path("/"), "enable")
    extension, l_bits = complete_enables(enable)
    enabled = {p for group in enable.values() for p,v in group}
    added = positions(graph["switches"]) - positions(before["switches"]) - levels.keys() - m_bits - boundary_bits.keys() - terminal_bits - {shared}
    check(len(added) == 1 and positions(graph["sites"]) - positions(before["sites"]) - boundary_bits.keys() == taps | enabled | l_bits,
          "new switch and E7 positions")
    delta = bitmap(taps | added)
    enable_delta = bitmap(enabled)
    expected = {s["name"] for s in graph["switches"][337:]
                if not (s["name"].startswith("p23_") and "_1_" in s["name"])}
    check(len(expected) == 106, "new routes")
    report = dict(groups=read(out, "inventory"), revision=(out/"revision.txt").read_text().strip(), cases={})
    report["unmodeled_zeroes"] = PAYLOAD_BITS - len(scope)
    constants, modes = independent_requirements()
    report["requirements"] = dict(constants=len(constants), modes=len(modes), shared=18, new_taps=len(taps),
                                  old_missing=4, enable_groups=14, active_enable_sites=26)
    for name, (key, _, _, count) in CASES.items():
        root = out/name/"delivery"
        prior = Path("/prior", name)
        settings, used, identity = actual(root, graph, key)
        occupied = {graph["sites"][i]["name"] for i in read(root, "layout")["sites"]}
        active = occupied & enable.keys()
        check(len(active) == 26 and len({frozenset(p for p,v in enable[k]) for k in active}) == 14,
              "active enable sites")
        check(all(settings[p] == v for k in active for p,v in enable[k]), "enable settings")
        check(constants.items() <= settings.items(), "incomplete tie code")
        check(modes.items() <= settings.items(), "incomplete mode code")
        check(len(scope - settings.keys()) == (3 if name in ("clock", "both", "one") else 8),
              "unselected clock count")
        check(read(root, "circuit") == read(prior, "circuit"), "circuit changed")
        old = read(prior, "report")["device_bindings"]
        mapping = {(s["from"], s["index"]):s["name"] for s in old["switches"]}
        routes = read(prior, "layout")["routes"]
        previous = {mapping[tuple(h)] for path in routes.values() for h in path}
        check(len(previous & expected) == 3 and used == previous | expected, "unexpected path")
        raw = (root/"image.bit").read_bytes()
        native = projection(raw)
        check(native == bitmap(p for p,v in settings.items() if v), "active settings")
        old_image = projection(Path("/before", name+".bit").read_bytes())
        previous_image = projection(Path("/previous", name+".bit").read_bytes())
        enabled_root = Path("/enabled", name)
        boundary.compare(enabled_root, root)
        check(read(root, "circuit") == read(enabled_root, "circuit"), "changed circuit")
        enabled_image = projection((enabled_root/"image.bit").read_bytes())
        check(levels.items() <= settings.items() and fx.keys() <= used and
              len(used & controls.keys()) == 17, "selected switch settings")
        selector = Path("/selector", name)
        selector_image = projection((selector/"image.bit").read_bytes())
        active_m = ingress.keys() & used
        check(len(active_m) == 6 and {ingress[k][0][0] for k in active_m} == m_bits,
              "active M controls")
        ingress_image = projection(Path("/ingress", name, "image.bit").read_bytes())
        change = bitmap(p for p,v in boundary_bits.items() if v)
        previous_root = Path("/boundary", name)
        previous_boundary = projection((previous_root/"image.bit").read_bytes())
        check(read(root, "layout") == read(previous_root, "layout"), "terminal routing")
        check(terminals.keys() <= used, "inactive terminal")
        declared = index(graph["switches"])
        for owner, ((bit, value),) in terminals.items():
            check(dict(bit=bit, value=bool(value)) in declared[owner]["writes"], "wrong terminal owner")
        terminal_image = projection(Path("/terminal", name, "image.bit").read_bytes())
        check(used & alternatives == {"p23_rst_0_0"} and settings[shared], "direct reset")
        reset_root = Path("/reset", name)
        reset_image = projection((reset_root/"image.bit").read_bytes())
        check(read(root, "layout") == read(reset_root, "layout"), "L routing changed")
        active_l = active & extension.keys()
        check(len(active_l) == 8 and {extension[k][0][0] for k in active_l} == l_bits, "active L controls")
        site_owners = index(graph["sites"])
        for owner, ((bit, value),) in extension.items():
            check(dict(bit=bit, value=bool(value)) in site_owners[owner]["writes"], "L binding")
        check(reset_image ^ native == bitmap(l_bits) and not reset_image & bitmap(l_bits), "L enable delta")
        check(terminal_image ^ reset_image == bitmap([shared]) and not terminal_image & bitmap([shared]),
              "missing reset setting")
        check(previous_boundary ^ terminal_image == bitmap(terminal_bits) and not previous_boundary & bitmap(terminal_bits),
              "terminal delta")
        check(ingress_image ^ previous_boundary == change and not (ingress_image & change), "boundary delta")
        check(selector_image ^ ingress_image == bitmap(m_bits) and selector_image & bitmap(m_bits) == 0,
              "ingress delta")
        check(enabled_image ^ selector_image == switch_delta and enabled_image & switch_delta == 0, "switch delta")
        check(previous_image ^ enabled_image == enable_delta and previous_image & enable_delta == 0, "enable delta")
        check(old_image ^ previous_image == delta and old_image & delta == 0, "old missing ones")
        reference = Path("/"+name+".bit").read_bytes()
        vendor = int.from_bytes(b"".join(parse(reference, "yadan_blink")), "big")
        check(native == vendor, "full payload mismatch")
        check(raw == frame_records(reference), "main record mismatch")
        check(not (vendor & ~bitmap(scope)), "set bit outside measured fields")
        check(not (vendor & bitmap(scope - settings.keys())), "unselected setting")
        if name == "base":
            first, initial, package, original = native, vendor, identity, raw
            report["rejected"] = corruptions(raw, native, scope, l_bits)
        check(package == identity, "device changed")
        check(native ^ first == vendor ^ initial and (native ^ first).bit_count() == count, "edit")
        report["cases"][name] = dict(changed=count, switches=len(used), added=len(expected),
                                    matched_record_bytes=len(raw), unselected=len(scope-settings.keys()),
                                    ones=native.bit_count(),
                                    written=len(settings), missed=(vendor & ~native).bit_count(),
                                    extra=(native & ~vendor).bit_count())
    alternate = out/"rst/delivery"
    alternate_settings, selected, part = actual(alternate, graph, 3)
    check(part == package and selected & alternatives == {"p23_rst_1_1"} and
          alternate_settings[shared], "indirect reset")
    check(selected - used == {"p23_rst_1_0", "p23_rst_1_1"} and used - selected == {"p23_rst_0_0"},
          "unrelated reroute")
    indirect = projection((alternate/"image.bit").read_bytes())
    check(indirect == bitmap(p for p,v in alternate_settings.items() if v), "indirect settings")
    report["alternate_reset"] = dict(switches=len(selected), changed=(indirect ^ first).bit_count(),
                                     common_bit=True)
    check(raw == original == (out/"recover/delivery/image.bit").read_bytes(), "restoration")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    {"merge":merge, "audit":audit}[sys.argv[1]]()
