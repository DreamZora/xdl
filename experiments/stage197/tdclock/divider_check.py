"""Compare the native fanout with all 15 physical receivers, including the fixed pad."""
from collections import defaultdict
from pathlib import Path
import json
import re
import sys

from frames import check, parse
from fanout import unique, flip
from mesh import declaration, switch
from pins import at, changes
from projection import frames
from readback import delta, payload, reject
from same import body, route_span
from trees import connect, endpoints, track, edges

# The ADC names are a direct observation boundary, not new package balls.
SITES = {"x2y2": "0123", "x2y3": "02", "x3y1": "012", "x3y2": "01", "x3y3": "01", "x15y8": "1"}
EDITS = {"base": (), "half": ("x2y2m",), "column": ("x2y",), "two": ("x2y", "x3y"),
         "all": ("x",), "restore": ()}


def observations(tile):
    images = []
    paths = {}
    for mask in range(4):
        root = Path("/samples", tile, str(mask))
        rows, terms, _ = endpoints((root/"check.pnl").read_text(), True)
        ends = [tile+".slice[1].clk", ("x15y9" if tile == "x15y8" else tile)+".slice[2].clk"]
        routes = connect(rows, terms)
        check(set(routes) == set(ends), "pair terminals")
        for i, end in enumerate(ends):
            route = routes[end]
            rail = 3*(mask >> i & 1)
            check(int(track(route)) == rail and route[-3] == end.split(".")[0]+f".clk{i}", "pair track")
            if not rail:
                paths[i] = route
        images.append(payload((root/"design.bit").read_bytes()))
    return images, paths


def accessors():
    return [(f"{tile}.slice[{z}].clk", tile+"ml"[int(z)//2]) for tile, zs in SITES.items() for z in zs]


def generate():
    taps = {}
    paths = {}
    for tile, zs in SITES.items():
        images, _ = observations(tile)
        base = images[0]
        a, b, c = [changes(data, base) for data in images[1:]]
        check([len(v) for v in (a-b, b-a, a & b, c-a-b)] == [4, 4, 6, 6], "calibration pattern")
        for i, field in enumerate((a-b, b-a)):
            if any(int(z)//2 == i for z in zs):
                taps[tile+"ml"[i]] = {p: at(base, p) for p in field}
        column = tile.split("y")[0]
        for rail, points in ((0, c-a-b), (3, a & b)):
            active = {p: at(base, p) ^ int(rail == 3) for p in points}
            check(paths.setdefault((column, rail), active) == active, "inconsistent column")
    sites = ['{name="osc",mode="ref",x=14,y=0,resources=["osc"],pad="34",pins={p="source"}}']
    wires = ["source"]
    resources = ["osc"]
    links = []
    idle = {}
    for rail in (0, 3):
        common = set.intersection(*(set(paths[col, rail].items()) for col in ("x2","x3","x15")))
        check(len(common) == 5, "common spine")
        spine = f"spine{rail}"
        wires.append(spine)
        links.append(switch(spine, "source", spine, sorted(common)))
        for col in ("x2","x3","x15"):
            edge = col+spine
            wires.append(edge)
            rest = set(paths[col, rail].items()) - common
            check(len(rest) == 1, "column bit")
            links.append(switch(edge, spine, edge, rest))
            for p, v in paths[col, rail].items():
                check(idle.setdefault(p, 1-v) != v, "trunk polarity")
    for name, values in taps.items():
        wires.append(name)
        for rail in (0, 3):
            origin = name.split("y")[0]+f"spine{rail}"
            links.append(switch(name+str(rail), origin, name,
                                [(p, v ^ int(rail == 3)) for p, v in sorted(values.items())]))
    check(len(idle) == 16 and len(set(idle).union(*taps.values())) == 52, "address aliases")
    pads = {"clk": "34"}
    for i, (terminal, tap) in enumerate([*accessors(), ("P23", "spine3")]):
        x, y = (1, 0) if terminal == "P23" else map(int, re.match(r"x(\d+)y(\d+)", terminal).groups())
        d, q = f"d{i}", f"q{i}"
        wires.extend([d, q])
        resources.extend([terminal, d, q])
        sites.append(f'{{name="{terminal}",mode="store",x={x},y={y},resources=["{terminal}"],'
                     f'pins={{pulse="{tap}",data="{d}",stored="{q}"}}}}')
        for wire, mode in ((d, "entry"), (q, "exit")):
            sites.append(f'{{name="{wire}",mode="{mode}",x={x},y={y},resources=["{wire}"],'
                         f'pad="{wire}",pins={{p="{wire}"}}}}')
            pads[f"{wire[0]}[{i}]"] = wire
    recipe = Path("/window.toml").read_text().split("[recipe]\n")[1].split("[modes.read]")[0]
    with Path("/model/device.toml").open("x") as stream:
        stream.write(declaration([p for p, v in idle.items() if v], wires, resources, sites, links, recipe))
    for case, prefixes in {**EDITS, "split": ("x2y2m",)}.items():
        disabled = [tap+("3" if tap.startswith(prefixes) else "0") for tap in sorted(taps)]
        if case == "split":
            disabled.append("x2y2m0")
        with Path("/model", case+".json").open("x") as stream:
            json.dump(dict(part="observed_mesh", package="clock_boundary", pins=pads, disabled_switches=disabled), stream)
    return dict(receivers=len(accessors())+1, taps=len(taps), switches=len(links), fields=52)


def model():
    rails = {}
    leaves = {}
    alternate = {}
    for tile in SITES:
        images, paths = observations(tile)
        states = defaultdict(list)
        for level, image in enumerate(images[1:]):
            for point in changes(image, images[0]):
                states[point].append(level+1)
        for label in {name for _, name in accessors() if name[:-1] == tile}:
            slot = int(label.endswith("l"))
            alternate[label] = paths[slot][:-2]
            leaves[label] = {p: at(images[0], p) for p, toggles in states.items() if toggles == [1+slot, 3]}
            check(len(leaves[label]) == 4, "leaf code")
        for r, response in ((0, [3]), (3, [1, 2, 3])):
            rails[tile, r] = {p: at(images[0], p) ^ int(r == 3) for p, toggles in states.items()
                              if toggles == response}
    return rails, leaves, alternate


def decode(data, rails, leaves):
    chosen = {}
    used = {}
    required = {}
    for name, bits in leaves.items():
        values = {at(data, p)^v for p, v in bits.items()}
        check(len(values) == 1, "tap code")
        chosen[name] = 3 * values.pop()
        used.update(rails[name[:-1], chosen[name]])
        required.update({p: at(data, p) for p in bits})
    # The registered output still samples on track 3 after all logic moves.
    pad = set.intersection(*(set(rails[tile, 3]) for tile in SITES))
    check(len(pad) == 5 and all(at(data, p) == rails["x2y2", 3][p] for p in pad), "output user")
    used.update({p: rails["x2y2", 3][p] for p in pad})
    for group in rails.values():
        for p, v in group.items():
            required[p] = v if p in used else 1-v
    check(len(required) == 52 and all(at(data, p) == v for p, v in required.items()), "clock use")
    check(sum(int.from_bytes(f, "big").bit_count() for f in data) == sum(required.values()), "extra writes")
    return chosen, required, pad


def reconcile(folder, chosen, data):
    report = json.loads((folder/"report.json").read_bytes())
    layout = json.loads((folder/"layout.json").read_bytes())
    cells = json.loads((folder/"circuit.json").read_bytes())["cells"]
    names = {c["name"]: c for c in cells}
    mapping = report["device_bindings"]
    sites = {c["name"]: mapping["sites"][i] for c, i in zip(cells, layout["sites"], strict=True)}
    clock = names["clk"]["outputs"]["O"]
    check(report["resources"] == dict(clock=1, dff=15, input=15, output=15)
          and report["implementation"] == "native" and report["timing"] == "not_verified"
          and report["board"] == "not_run" and sites["clk"]["pad"] == "34", "boundary")
    for i, (terminal, group) in enumerate([*accessors(), ("P23","spine3")]):
        cell = names[f"sample[{i}]"]
        site = sites[cell["name"]]
        check(cell["inputs"] == {"CLK": clock, "D": names[f"d[{i}]"]["outputs"]["O"]}
              and cell["outputs"] == {"Q": names[f"q[{i}]"]["inputs"]["I"]}
              and site["name"] == terminal and site["pins"]["pulse"] == group, "physical consumer")
    selected = {tap+str(rail) for tap, rail in chosen.items()}
    selected |= {tap.split("y")[0]+"spine"+str(rail) for tap, rail in chosen.items()}
    selected |= {"spine3"} | {"spine"+str(rail) for rail in chosen.values()}
    choices = {(s["from"], s["index"]): s for s in mapping["switches"]}
    actual = [choices[tuple(hop)] for hop in layout["routes"][str(clock)]]
    check({s["name"] for s in actual} == selected and len(selected) == report["switches"], "branches")
    writes = [w for s in actual for w in s["writes"]]
    unique([w["bit"] for w in writes])
    check(all(at(data, w["bit"]) == w["value"] for w in writes), "committed switches")
    return report["data_sha256"]


def reroute(text, alternate, choices):
    rows, terms, nets = endpoints(text, True)
    original = connect(rows, terms)
    pad, = [key for key in terms if ".pad[" in key]
    check(set(original) == {name for name, _ in accessors()} | {pad}, "all clock terminals")
    check(all(track(p) == "3" for p in original.values()), "original track")
    selected = {pad: original[pad]}
    for terminal, tap in accessors():
        path = original[terminal]
        if choices[tap] == 0:
            prefix = alternate[tap]
            check(prefix[-1] == path[-3], "same half")
            path = prefix + path[-2:]
        selected[terminal] = path
    if original == selected:
        return text, selected
    desired = list(dict.fromkeys(edge for path in selected.values()
                               for edge in zip(("x14y0.inck_2", *path), path)))
    check(connect(desired, terms) == selected, "clock branch sharing")
    used = {dst for name, net in nets.items() if name != "clk_dup_1" for _, dst in edges(net)}
    check(used.isdisjoint(dst for _, dst in desired), "another net uses clock path")
    start, end = route_span(text, "clk")
    updated = text[:start] + "\n".join(f"\t\t\t{a},{b};" for a, b in desired) + text[end:]
    return updated, selected


def compare(report):
    rails, leaves, alternate = model()
    original = Path("/original.pnl").read_text()
    audit = Path("/reference").exists()
    if audit:
        vendor = parse(Path("/original.bit").read_bytes(), "yadan_blink")
    for i, (key, prefixes) in enumerate(EDITS.items()):
        folder = Path("/native", key, "delivery")
        raw = (folder/"image.bit").read_bytes()
        data = frames(raw)
        choices, required, pad = decode(data, rails, leaves)
        check(choices == {name: 0 if name.startswith(prefixes) else 3 for name in leaves}, "requested tracks")
        current = reconcile(folder, choices, data)
        if i == 0:
            first, base, identity = raw, data, current
        check(current == identity, "compiled identity")
        moved = changes(data, base)
        check(len(moved) == [0, 10, 23, 41, 47, 0][i], "edit count")
        wanted, expected = reroute(original, alternate, choices)
        progress = report[key] = dict(changed=len(moved), receivers=len(expected), selected_zero=sum(
            track(path) == "0" for path in expected.values()))
        if key == "all":
            progress["faults"] = [reject("output user", decode, flip(raw, min(pad)), rails, leaves),
                                  reject("tap code", decode, flip(raw, min(leaves["x2y2m"])), rails, leaves)]
            rows, terms, _ = endpoints(wanted, True)
            progress["faults"].append(reject("missing sink", connect, [(a,b) for a,b in rows
                                               if b != accessors()[0][0]], terms))
        if not audit:
            for ext, content in (("pnl", wanted.encode()), ("adc", Path("/adc").read_bytes())):
                with Path("/inputs", key+"."+ext).open("xb") as out:
                    out.write(content)
            continue
        root = Path("/reference", key)
        log = (root/"td.log").read_text(errors="replace")
        check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0
              and "read_adc ./original.adc" in log and not re.search("error:|warning:", log, re.I), "reload")
        after = (root/"td/check.pnl").read_text()
        check(body(after) == body(wanted), "changed PNL")
        rows, actual, _ = endpoints(after, True)
        check(connect(rows, actual) == expected, "changed path")
        ref = parse((root/"td/design.bit").read_bytes(), "yadan_blink")
        progress.update(absolute=len(required), wrong=sum(at(ref, p) != v for p, v in required.items()),
                        other_changes=len(changes(ref, vendor) ^ moved))
        check(not progress["wrong"] and delta(ref, vendor) == delta(data, base), "divider clock fields")
    check(raw == first, "restore")


if __name__ == "__main__":
    if sys.argv[1] == "generate":
        print(json.dumps(generate(), indent=2))
    else:
        report = {}
        try:
            compare(report)
        finally:
            print(json.dumps(report, indent=2))
