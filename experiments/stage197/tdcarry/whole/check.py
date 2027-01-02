"""Read-only audit of the expanded divider. No image writer or external dependencies."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import sys
import tomllib

from frames import Difference, FRAMES, WIDTH, SEEDS, STRATEGIES, check, crc16, parse

REVISION = "d1bfd340b15ad125eb5839a5dc7c19a94eb9c9af30af8b0e79e520d569beb5aa"
PAYLOAD_BITS = 8 * FRAMES * WIDTH
HEAD = bytes.fromhex("0020ecf004eb")
PACKET = WIDTH + 8
CASES = dict(base=(3, 0, "base", 0), zero=(0, 0, "base", 2), clock=(0, 0, "all", 49),
             both=(0, 4194305, "all", 51), one=(1, 4194305, "all", 51),
             single=(1, 0, "base", 2), restore=(3, 0, "restore", 0))


def description(label):
    return tomllib.loads(Path("/"+label+".toml").read_text())


def positions(records):
    return {w["bit"] for s in records for w in s.get("writes", ())}


def index(records):
    lookup = {r["name"]: r for r in records}
    check(len(lookup) == len(records), "duplicate owner")
    return lookup


def bitmap(addresses):
    data = bytearray(FRAMES * WIDTH)
    for p in addresses:
        check(0 <= p < PAYLOAD_BITS, "address range")
        data[p // 8] |= 128 >> (p % 8)
    return int.from_bytes(data, "big")


def count_frames(value):
    raw = value.to_bytes(FRAMES * WIDTH, "big")
    blank = bytes(WIDTH)
    return sum(raw[i:i+WIDTH] != blank for i in range(0, len(raw), WIDTH))


def summary(bits):
    return dict(bits=bits.bit_count(), frames=count_frames(bits))


def separate(groups):
    all_bits = set()
    for points in groups.values():
        check(points.isdisjoint(all_bits), "ownership collision")
        all_bits.update(points)
    return all_bits


def ownership():
    # Derive the footprint from the separate archived packages, not the
    # combined package or an XOR against the target bitstream.
    source = description("initial")
    switches = source["switches"]
    fixed = index(source["sites"])
    logic = description("editable")
    pads = index(description("pads")["sites"])
    inputs = index(description("selectors")["sites"])
    routing = description("routes")
    sites = index(routing["sites"])
    check(len(sites) == 102 and pads.keys() == inputs.keys() == fixed.keys() == sites.keys(),
          "site inventory")
    check(len(switches) == 26 and routing["switches"][:26] == switches, "clock switches")
    hops = routing["switches"][26:]
    check(len(hops) == 311 and all(s["name"].startswith("hop") for s in hops), "data switches")
    rows = logic["modes"]["ten"]["nodes"][0]["offsets"]
    check(set(rows) == positions([fixed["ten"]]) and len(rows) == 16, "original lookup rows")
    ordinary = positions(fixed.values())
    clock = positions(switches)
    groups = dict(fixed=ordinary-set(rows), editable=set(rows), clock=clock,
                  pads=positions(pads.values()) - ordinary,
                  sources=positions(inputs.values()) - ordinary, data=positions(hops))
    mask = separate(groups)
    check({k:len(v) for k,v in groups.items()} ==
          dict(fixed=868, editable=16, clock=52, pads=18, sources=26, data=1947), "field sizes")
    check(len(mask) == 2927 and not routing["ones"], "observation size")
    check(source["recipe"] == dict(order="msb", crc="umts", block_length=2, frames=[
        dict(data=[236,240,4,235]), dict(source=[0,488], checksum=True, zero_pad=4),
        dict(source=[3904,488], repeat=dict(count=1258), reset=True, checksum=True, zero_pad=4)]),
        "source framing")
    # Append only the disjoint new writes and preserve the route pins.
    for name, site in sites.items():
        base = fixed[name]
        check(site["writes"] == base["writes"], "route changed a site write")
        for origin, family in ((inputs, "sources"), (pads, "pads")):
            item = origin[name]
            check(item["mode"] == base["mode"] and item["resources"] == base["resources"],
                  "different resource")
            additions = [w for w in item["writes"] if w["bit"] in groups[family]]
            check(item["writes"] == base["writes"] + additions, "extra or missing source field")
            site["writes"].extend(additions)
    del sites["ten"]["writes"]
    sites["ten"]["base"] = 0
    expected = dict(routing, revision="joined-expanded-1", requires=logic["requires"],
                    modes=logic["modes"], recipe=source["recipe"])
    return groups, expected, rows


def authorize(graph, expected, rows, groups):
    # Reject a wider write set even if all extra fields happen to match TD.
    check(graph["ones"] == [], "unowned initialization")
    check(graph["recipe"] == expected["recipe"], "transport changed")
    lookup = graph["modes"]["ten"]["nodes"][0]["offsets"]
    check(lookup == rows, "wrong logical row addresses")
    allowed = set().union(*groups.values())
    for item in graph["sites"] + graph["switches"]:
        writes = item.get("writes", [])
        bits = positions([item])
        check(len(writes) == len(bits), "duplicate setting")
        check(bits <= allowed, "unowned fixed setting")
    check(graph == expected, "wrong owner or missing declaration")


def match_bindings(graph, bindings):
    for k in ("wires", "resources", "pools", "schema", "revision", "requires"):
        check(graph[k] == bindings[k], "compiled graph identity")
    check(bindings["modes"].keys() == graph["modes"].keys(), "compiled modes")
    for key, mode in graph["modes"].items():
        expanded = dict(mode, arcs=[])
        if mode["role"] == "logic":
            expanded["nodes"] = [dict(mode["nodes"][0], start=None)]
        check(bindings["modes"][key]["declaration"] == expanded, "compiled declaration")
    for site, bound in zip(graph["sites"], bindings["sites"], strict=True):
        check(all(site.get(k) == bound[k] for k in
                  ("name", "pins", "mode", "resources", "pad", "base", "x", "y")), "compiled site")
        check(site.get("writes", []) == bound["writes"], "site writes")
    wires = {name:i for i, name in enumerate(graph["wires"])}
    next_index = Counter()
    edges = {}
    for switch, bound in zip(graph["switches"], bindings["switches"], strict=True):
        src, dst = wires[switch["from"]], wires[switch["to"]]
        which = (src, next_index[src])
        next_index[src] += 1
        check((bound["from"],bound["index"]) == which and bound["to"] == dst, "switch identity")
        check(bound["name"] == switch["name"] and bound["writes"] == switch["writes"]
              and bound["claims"] == switch.get("claims", {}) and not bound["invert"], "switch binding")
        edges[which] = switch
    return edges


def active_settings(graph, root, key, groups, rows):
    report = json.loads((root/"report.json").read_bytes())
    check(dict(top="divider", revision="joined-expanded-1", part="observed_mesh",
               package="clock_boundary", status="ok", board="not_run", timing="not_verified",
               seed=1, implementation="native", image_bytes=624470).items() <= report.items(),
          "wrong producer or scope")
    edges = match_bindings(graph, report["device_bindings"])
    layout = json.loads((root/"layout.json").read_bytes())
    cells = json.loads((root/"circuit.json").read_bytes())["cells"]
    values = {}
    repeated = 0
    occupied = set()
    for i, cell in zip(layout["sites"], cells, strict=True):
        site = graph["sites"][i]
        check(occupied.isdisjoint(site["resources"]), "site conflict")
        occupied.update(site["resources"])
        if site["name"] == "ten":
            check(cell["kind"] == "lut" and cell["params"] == [int(j == key) for j in range(16)],
                  "comparison parameters")
            values.update({p: j == key for j,p in enumerate(rows)})
        for setting in site.get("writes", []):
            p, v = setting["bit"], setting["value"]
            repeated += int(p in values)
            check(values.setdefault(p, v) == v, "opposed writes")
    check(len(cells) == 79 and repeated == 36 and len(values) == 928, "active site coverage")
    selected = [edges[tuple(hop)] for path in layout["routes"].values() for hop in path]
    check(len(selected) == report["switches"], "switch count")
    check(sum(s["name"].startswith("hop") for s in selected) == 185, "data switches")
    check(not set(report["disabled_switches"]).intersection(s["name"] for s in selected),
          "selected disabled switch")
    for switch in selected:
        for setting in switch["writes"]:
            p = setting["bit"]
            check(p not in values, "active switch overlap")
            values[p] = setting["value"]
    inactive = set().union(*groups.values()) - values.keys()
    check(inactive <= groups["clock"], "missing active field")
    # This observation package has no initial ones. Track inactive clock
    # addresses separately from the writes, even though all were checked.
    return bitmap(p for p, value in values.items() if value), len(inactive), report["data_sha256"]


def projection(raw):
    check(len(raw) == 624470 and raw.startswith(HEAD), "wrong projection")
    body = bytearray()
    for n in range(FRAMES):
        start = len(HEAD) + n * PACKET
        record = raw[start:start+PACKET]
        check(record[:2] == b"\x0f\x70" and record[-4:] == bytes(4), "frame format")
        data = record[2:2+WIDTH]
        check(crc16((HEAD[2:] if n == 0 else b"") + data) == int.from_bytes(record[-6:-4],"big"),
              "frame checksum")
        body.extend(data)
    return int.from_bytes(body, "big")


def check_image(actual, wanted, footprint):
    check(not actual & ~footprint, "unowned set bit")
    check(actual == wanted, "wrong field value")


def check_delta(base, current, expected, footprint):
    changed = current ^ base
    check(not changed & ~footprint, "unattributed change")
    check(changed == expected, "different edits")


def flip(raw, position):
    # Only in-memory corruption of one local payload bit. Preserve its
    # packet CRC to ensure the ownership check is the rejecting layer.
    frame, p = divmod(position, WIDTH*8)
    start = len(HEAD) + PACKET*frame + 2
    broken = bytearray(raw)
    broken[start+p//8] ^= 128 >> (p%8)
    data = broken[start:start+WIDTH]
    broken[start+WIDTH:start+WIDTH+2] = crc16((HEAD[2:] if not frame else b"")+data).to_bytes(2,"big")
    return broken


def reject(reason, operation, *args):
    try:
        operation(*args)
    except Difference as exc:
        check(str(exc) == reason, f"{reason} rejected instead at {exc}")
        return reason
    raise Difference("missed "+reason)


def faults(graph, expected, rows, groups, raw, native, vendor, full):
    mask = bitmap(set().union(*groups.values()))
    outside = vendor & ~mask
    check(outside != 0, "no unknown one for injection")
    unknown = PAYLOAD_BITS - outside.bit_length()
    results = {}

    def bad(label, reason, damage):
        copy = deepcopy(graph)
        damage(copy)
        results[label] = reject(reason, authorize, copy, expected, rows, groups)

    def site(table, name):
        return index(table["sites"])[name]["writes"]

    def omit_zero(table):
        settings = site(table, "segment0")
        settings.remove(next(w for w in settings if not w["value"]))

    def move_owner(table):
        site(table, "P23").append(site(table, "segment0").pop())

    def conflict(table):
        w = site(table, "segment0")[0]
        site(table, "P23").append(dict(bit=w["bit"],value=not w["value"]))

    def wrong_group():
        changed = deepcopy(groups)
        changed["sources"].add(next(iter(groups["pads"])))
        separate(changed)

    results["alias"] = reject("ownership collision", wrong_group)
    bad("moved", "wrong owner or missing declaration", move_owner)
    bad("opposite", "wrong owner or missing declaration", conflict)
    bad("omit_zero", "wrong owner or missing declaration", omit_zero)
    bad("row", "wrong logical row addresses",
        lambda t:t["modes"]["ten"]["nodes"][0]["offsets"].pop())
    bad("preset", "unowned initialization", lambda t:t["ones"].append(unknown))
    bad("constant", "unowned fixed setting",
        lambda t:site(t,"P23").append(dict(bit=unknown,value=True)))
    bad("prefix", "transport changed", lambda t:t["recipe"]["frames"].insert(0, dict(data=[0])))
    results["truncated"] = reject("wrong projection", projection, raw[:-1])
    results["tool_output"] = reject("wrong projection", projection, full)
    results["truth"] = reject("wrong field value", check_image, projection(flip(raw, rows[0])), native, mask)
    padded = projection(flip(raw, unknown))
    check((vendor^padded).bit_count()+1 == (vendor^native).bit_count(), "fault not closer to TD")
    results["copied_one"] = reject("unowned set bit", check_image, padded, native, mask)
    results["unexpected"] = reject("unattributed change", check_delta, native, padded, 0, mask)
    authorize(graph, expected, rows, groups)
    check_image(projection(raw), native, mask)
    return results


def split(mask, baseline):
    return dict(total=summary(mask), base_one=summary(mask & baseline), base_zero=summary(mask & ~baseline))


def history(mask, baseline):
    seen = 0
    report = {}
    for design in ("yadan_blink", "hand_blink", "yadan_monitor"):
        changed = 0
        observations = 0
        for strategy in STRATEGIES:
            for seed in SEEDS:
                raw = Path("/archive", design, f"{strategy}-{seed}.bit").read_bytes()
                current = int.from_bytes(b"".join(parse(raw, design)), "big")
                if (design, strategy, seed) == ("yadan_blink", "default", 1):
                    check(current == baseline, "different initial layout")
                changed |= (current ^ baseline) & mask
                observations += 1
        report[design] = dict(samples=observations, seen=split(changed, baseline),
                              new=split(changed & ~seen, baseline))
        seen |= changed
    return dict(groups=report, variable=split(seen, baseline),
                not_distinguished=split(mask & ~seen, baseline))


def main(report):
    original = json.loads(Path("/frozen.json").read_bytes())
    check(Path("/revision.txt").read_text().strip() == original["revision"] == REVISION, "producer")
    check(json.loads(Path("/observed.json").read_bytes()) == original, "changed baseline record")
    cases = original["cases"]["expanded"]
    check(cases.keys() == CASES.keys() | {"faults"}, "case set")
    groups, expected, rows = ownership()
    graph = description("active")
    authorize(graph, expected, rows, groups)
    footprint = bitmap(set().union(*groups.values()))
    outside = ((1 << PAYLOAD_BITS)-1) ^ footprint
    report.update(revision=REVISION, python=sys.version.split()[0], frames=FRAMES,
                  payload_bits=PAYLOAD_BITS, projection_bytes=624470, td_file_bytes=629639,
                  board="not_run", timing="not_verified", whole_device="incomplete",
                  window=summary(footprint), groups={k:len(v) for k,v in groups.items()}, cases={})
    changed = 0
    for name, (key, init, clock, count) in CASES.items():
        root = Path("/"+name)
        record = cases[name]
        check(dict(key=key, init=init, clock=clock, changed=count, absolute=2927, wrong=0, receivers=73,
                   route_bits=1947, steps=185, nets=47, states=16777216).items() <= record.items(), "case")
        plan = (root/"check.pnl").read_text()
        check(plan[plan.index("Pnl Version:"):] == (root/"requested.pnl").read_text(), "placement")
        native_bytes = (root/"image.bit").read_bytes()
        native = projection(native_bytes)
        wanted, inactive, device = active_settings(graph, root, key, groups, rows)
        check_image(native, wanted, footprint)
        reference = (root/"reference.bit").read_bytes()
        vendor = int.from_bytes(b"".join(parse(reference, "yadan_blink")), "big")
        check(not (vendor ^ native) & footprint, "window disagreement")
        if name == "base":
            base, first, identity, initial = native, native_bytes, device, vendor
            report["faults"] = faults(graph, expected, rows, groups, native_bytes, native, vendor, reference)
        check(device == identity, "package identity")
        delta = native ^ base
        check_delta(initial, vendor, delta, footprint)
        check(delta.bit_count() == count, "change count")
        changed |= delta
        report["cases"][name] = dict(changed=summary(delta), inactive_clock=inactive,
                                     explicit=footprint.bit_count()-inactive, window_ones=native.bit_count(),
                                     unknown_ones=(vendor & outside).bit_count(),
                                     mismatches=(vendor ^ native).bit_count())
        if name == "restore":
            check(native_bytes == first == Path("/base/image.bit").read_bytes(), "native restore")
            before = parse(Path("/base/reference.bit").read_bytes(), "yadan_blink")
            check(vendor == initial == int.from_bytes(b"".join(before),"big"), "TD restore")
    report["varying_union"] = summary(changed)
    report["outside"] = split(outside, initial)
    report["history"] = history(outside, initial)
    report["restored"] = True


if __name__ == "__main__":
    result = {}
    try:
        main(result)
    finally:
        print(json.dumps(result, indent=2))
