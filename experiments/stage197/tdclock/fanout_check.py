"""Build a single shared tree from the incidence of observed switching groups."""
from collections import defaultdict
from itertools import combinations
import json
from pathlib import Path
import re
import sys

from frames import check, crc16
from mesh import declaration, load, responses, switch
from pins import at, changes
from projection import frames
from readback import delta, payload, reject
from trees import connect, endpoints, track


def compile_graph(local):
    idle, taps, groups = {}, {}, defaultdict(list)
    nodes = {}
    wires = ["root"]
    resources = ["ref"]
    sites = ['{name="clock",mode="ref",x=14,y=0,resources=["ref"],pad="34",pins={p="root"}}']
    links = []
    for r, pattern in ((0, 4), (3, 7)):
        destinations = defaultdict(set)
        for tile, fields in local.items():
            for p, level in fields[pattern]:
                value = level ^ int(r == 0)
                check(idle.setdefault(p, value) == value, "opposed trunk")
                destinations[p].add(tile)
        for p, tiles in destinations.items():
            groups[r, frozenset(tiles)].append((p, 1-idle[p]))
    check(len(idle) == sum(map(len, groups.values())), "rail alias")
    for (r, area), values in sorted(groups.items(), key=lambda item: (-len(item[0][1]), sorted(item[0][1]), item[0][0])):
        for rail, peer in nodes:
            if r == rail:
                check(not (area & peer) or area < peer, "non-nested sharing")
        parent = min((peer for rail, peer in nodes if rail == r and area < peer), key=len, default=None)
        wire = "branch"+str(len(nodes))
        nodes[r, area] = wire
        wires.append(wire)
        links.append(switch(wire, nodes[r, parent] if parent else "root", wire, values))

    for tile, fields in local.items():
        x, y = map(int, re.fullmatch(r"x(\d+)y(\d+)", tile).groups())
        for i, role in enumerate("ml"):
            label = tile+role
            clk, d, q = label+"_clk", label+"_d", label+"_q"
            wires.extend([clk, d, q])
            resources.extend([label, d, q])
            sites.append(f'{{name="{label}",mode="store",x={x},y={y},resources=["{label}"],'
                         f'pins={{pulse="{clk}",data="{d}",stored="{q}"}}}}')
            for wire, mode in ((d, "entry"), (q, "exit")):
                sites.append(f'{{name="{wire}",mode="{mode}",x={x},y={y},resources=["{wire}"],'
                             f'pad="{wire}",pins={{p="{wire}"}}}}')
            for p, _ in fields[5+i]:
                check(p not in taps and p not in idle, "leaf alias")
                taps[p] = label
            for r in (0, 3):
                subset = min((area for rail, area in nodes if rail == r and tile in area), key=len)
                levels = [(p, v ^ int(r == 3)) for p, v in fields[5+i]]
                links.append(switch(label+str(r), nodes[r, subset], clk, levels))

    recipe = Path("/window.toml").read_text().split("[recipe]\n")[1].split("[modes.read]")[0]
    with Path("/model/device.toml").open("x") as f:
        f.write(declaration([p for p, v in idle.items() if v], wires, resources, sites, links, recipe))
    return dict(tiles=len(local), leaf_bits=len(taps), trunk_bits=len(idle), groups=len(groups),
                switches=len(links), wires=len(wires), sites=len(sites))


def calibrate():
    samples = json.loads(Path("/pairs.json").read_bytes())
    local = {tile: responses(tile, pair) for tile, pair in samples.items()}
    counts = {}
    for a, b in combinations(local, 2):
        counts[a+"-"+b] = [len(set(local[a][n]) & set(local[b][n])) for n in (4, 7)]
    print(json.dumps(dict(overlap=counts, model=compile_graph(local)), indent=2))


def calibration():
    samples = json.loads(Path("/pairs.json").read_bytes())
    rails, taps = {}, {}
    for tile, pair in samples.items():
        base, first, second, both = [load(tile, pair, i)[0] for i in range(4)]
        a, b, c = [changes(data, base) for data in (first, second, both)]
        for role, points in (("m", a-b), ("l", b-a)):
            taps[tile+role] = {p: at(base, p) for p in points}
        for rail, points in ((0, c-a-b), (3, a & b)):
            rails[tile, rail] = {p: at(base, p) ^ int(rail == 3) for p in points}
    return rails, taps


def unique(positions):
    check(len(positions) == len(set(positions)), "duplicated shared write")


def decode(data, rails, taps, labels):
    chosen = []
    values = {}
    for label in labels:
        states = {at(data, p) ^ v for p, v in taps[label].items()}
        check(len(states) == 1 and len(taps[label]) == 4, "inconsistent tap")
        chosen.append(3*states.pop())
        values.update({p: at(data, p) for p in taps[label]})
    active = {}
    for label, rail in zip(labels, chosen, strict=True):
        active.update(rails[label[:-1], rail])
    required = dict(values)
    for code in rails.values():
        for p, v in code.items():
            required[p] = v if p in active else 1-v
    check(all(at(data, p) == v for p, v in active.items()), "missing active trunk")
    check(all(at(data, p) == v for p, v in required.items()), "stale trunk")
    check(sum(int.from_bytes(f, "big").bit_count() for f in data) == sum(required.values()), "stray bit")
    return chosen, active, values


def reconcile(root, labels, chosen, active, values):
    receipt = json.loads((root/"report.json").read_bytes())
    layout = json.loads((root/"layout.json").read_bytes())
    cells = json.loads((root/"circuit.json").read_bytes())["cells"]
    check(receipt["status"] == "ok" and receipt["implementation"] == "native" and len(cells) == 7
          and receipt["timing_analysis"]["signoff"] == "not_verified" and receipt["board"] == "not_run",
          "delivery boundary")
    records = receipt["device_bindings"]
    by_name = {c["name"]: c for c in cells}
    sites = {c["name"]: records["sites"][i] for c, i in zip(cells, layout["sites"], strict=True)}
    clock = by_name["clk"]["outputs"]["O"]
    check(sites["clk"]["pad"] == "34" and by_name["clk"]["kind"] == "clock", "source")
    paths = layout["routes"][str(clock)]
    index = {(s["from"], s["index"]): s for s in records["switches"]}
    edges = [index[tuple(hop)] for hop in paths]
    writes = [w for edge in edges for w in edge["writes"]]
    unique([w["bit"] for w in writes])
    check({w["bit"]: int(w["value"]) for w in writes} == active | values, "switch footprint")
    for i, label in enumerate(labels):
        reg = by_name[f"held[{i}]"]
        check(reg["kind"] == "dff" and sites[reg["name"]]["name"] == label
              and reg["inputs"] == {"CLK": clock, "D": by_name[f"d[{i}]"]["outputs"]["O"]}
              and reg["outputs"] == {"Q": by_name[f"q[{i}]"]["inputs"]["I"]}, "DFF mapping")
        for port in "dq":
            check(sites[f"{port}[{i}]"]["pad"] == label+"_"+port, "direct binding")
        check(any(e["name"] == label+str(chosen[i]) for e in edges), "leaf")
    check(len(paths) == receipt["switches"], "non-clock routes")
    return receipt["data_sha256"]


def flip(raw, address):
    data = bytearray(raw)
    frame, bit = divmod(address, 3904)
    start = 6+496*frame
    data[start+2+bit//8] ^= 128 >> (bit % 8)
    prefix = bytes() if frame else raw[2:6]
    data[start+490:start+492] = crc16(prefix+data[start+2:start+490]).to_bytes(2, "big")
    return frames(data)


def audit(report):
    rails, taps = calibration()
    all_trunks = set().union(*rails.values())
    identity = None
    for key, sites in json.loads(Path("/remote.json").read_bytes()).items():
        summary = report[key] = dict(changed=[], absolute=0, unused_trunk_values=0, unused_wrong=0)
        labels = [sites[0][:-2]+"m", sites[1][:-2]+"l"]
        fields = set().union(*(rails[name[:-1], r] for name in labels for r in (0, 3)))
        common = set(rails[sites[0][:-2], 0]) & rails[sites[1][:-2], 0].keys()
        summary["shared"] = len(common)
        faults = summary["faults"] = []
        for mask in range(5):
            folder = Path("/native", key, str(mask), "delivery")
            raw = (folder/"image.bit").read_bytes()
            data = frames(raw)
            chosen, active, values = decode(data, rails, taps, labels)
            current = reconcile(folder, labels, chosen, active, values)
            if identity is None:
                identity = current
            check(current == identity, "different device")
            ref = Path("/remote", f"{key}-{mask}", "td")
            vendor = payload((ref/"design.bit").read_bytes())
            rows, terms, _ = endpoints((ref/"check.pnl").read_text(), True)
            paths = connect(rows, terms)
            ends = [f"{site[:-2]}.slice[{site[-1]}].clk" for site in sites]
            check(set(terms) == set(ends) and set(terms.values()) == {"CLK"}, "actual endpoints")
            check([int(track(paths[end])) for end in ends] == chosen ==
                  [3*(mask >> i & 1) for i in range(2)], "clock choices")
            needed = fields | values.keys()
            check(all(at(vendor, p) == at(data, p) for p in needed), "absolute levels")
            summary["absolute"] += len(needed)
            summary["unused_trunk_values"] += len(all_trunks-fields)
            summary["unused_wrong"] += sum(at(vendor, p) != at(data, p) for p in all_trunks-fields)
            if mask == 0:
                original, base, first = vendor, data, raw
                faults.append(reject("duplicated shared write", unique,
                                     [*rails[sites[0][:-2], 0], *rails[sites[1][:-2], 0]]))
                faults.append(reject("inconsistent tap", decode, flip(raw, min(values)), rails, taps, labels))
            movement = delta(data, base)
            check(movement == delta(vendor, original), "full payload delta")
            summary["changed"].append(sum(word.bit_count() for word in movement.values()))
            if mask in (0, 1, 3):
                reason = "stale trunk" if mask == 3 else "missing active trunk"
                faults.append(reject(reason, decode, flip(raw, min(common)), rails, taps, labels))
        check(raw == first, "restoration")
        summary["restored"] = True


if __name__ == "__main__":
    if sys.argv[1] == "prepare":
        calibrate()
    elif sys.argv[1] == "audit":
        report = {}
        try:
            audit(report)
        finally:
            print(json.dumps(report, indent=2))
