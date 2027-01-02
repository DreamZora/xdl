"""Resolve a disjoint residual and group by archived occupancy patterns."""
from collections import Counter, defaultdict
from pathlib import Path
import json

import classify
import feedback
from frames import parse, check
import gaps
import learn
from pins import at, changes
from prior import CASES
from scope import active, footprint, load


def data(path):
    return json.loads(Path("/"+path+".json").read_bytes())


def save(label, obj):
    with Path("/out", label+".json").open("x") as dst:
        json.dump(obj, dst)


def recover(summary, profiles, locate):
    graph = load("/combined.toml")
    previous = footprint(graph)
    revision = Path("/revision.txt").read_text().strip()
    check(len(previous) == 4205 and revision.startswith("b8f04b7f"), "unexpected model")
    summary.update(revision=revision, previous=len(previous))
    for name,(key,init,_,_) in CASES.items():
        root = Path("/"+name)
        td = parse((root/"design.bit").read_bytes(), "yadan_blink")
        image, _ = active(graph, root, key)
        missing = changes(td, image)
        check(len(missing) == 49 and missing.isdisjoint(previous) and
              all(at(td,p) for p in missing), "different baseline")
        if name == "base":
            first = missing
            text = (root/"check.pnl").read_text()
        check(missing == first, "unstable baseline")
    aliases = classify.grid_candidates(missing, profiles, locate)
    outside = missing-aliases.keys()
    reset = set()
    cells = feedback.netlist(text)
    ref = locate("x1y56z0")[0]
    constants = data("constants")
    for cell in cells.values():
        if "SRMUX" in cell.attrs:
            x, y, z = cell.xyz
            delta = locate(f"x{x}y{y}z0")[0]-ref
            reset.update(p+delta for p in constants[str(z)]["SRMUX"]["positions"])
    check(len(outside) == 43 and len(outside & reset) == 2, "residual split")
    scope = outside-reset
    summary.update(original=len(first), outside=len(outside), reset=len(outside & reset), scope=len(scope))
    return cells, sorted(scope)


def audit(summary):
    profiles, locate = gaps.install()
    learn.extend(profiles)
    cells, points = recover(summary, profiles, locate)
    grid = {(x,y):locate(f"x{x}y{y}z0")[0] for x in range(1,40) if x % 8 for y in range(1,71)}
    ref = grid[1,56]
    dx = abs(grid[2,56]-ref)//3904
    dy = abs(grid[1,55]-ref)
    groups = {}
    for p in points:
        def distance(pos):
            frame, bit = divmod(pos, 3904)
            f, b = divmod(p, 3904)
            return abs(f-frame)/dx + abs(b-bit)/dy

        xy = min(grid, key=lambda xy:distance(grid[xy]))
        delta = p-grid[xy]
        groups[p] = dict(pos=p, anchor=xy, relative=delta,
                         distance=round(distance(grid[xy]),2),
                         slices=[c.xyz[-1] for c in cells.values() if c.xyz[:2] == xy],
                         transitions=[])
    save("addresses", groups)
    history = data("history")
    check(len(history) == len(set(history)) == 234, "layout inventory")
    for name in history:
        image = parse(Path("/history", name+".bit").read_bytes(), name.split("/")[0])
        for p in groups:
            groups[p]["transitions"].append(at(image,p))
    save("cross", groups)
    counts = Counter()
    for point in groups.values():
        if point["distance"] > 1:
            label = "beyond_pitch"
        elif point["slices"]:
            label = "near_used"
        else:
            label = "near_empty"
        if all(point["transitions"]):
            label += "_invariant"
        counts[label] += 1
    summary.update(layouts=len(history), patterns=len({tuple(i["transitions"]) for i in groups.values()}),
                   by_distance=counts)


if __name__ == "__main__":
    result = {}
    try:
        audit(result)
    finally:
        print(json.dumps(result, indent=2))
