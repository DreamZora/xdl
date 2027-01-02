"""Compare the native fanout with all 15 physical receivers, including the fixed pad."""
from pathlib import Path
import json
import re
import sys

from frames import check
from mesh import declaration, switch
from pins import at, changes
from readback import payload
from trees import connect, endpoints, track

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


if __name__ == "__main__":
    if sys.argv[1] == "generate":
        print(json.dumps(generate(), indent=2))
