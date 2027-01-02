"""Separate absent and duplicated routing hops from LUT truth evidence."""
from collections import Counter
import json
from pathlib import Path
import re

from frames import check
import pins
import predict
from readback import reject
from transfer import extend, samples
from workloads import truth

EXPECTED = dict(a=0xaaaa, b=0xcccc, c=0xf0f0, d=0xff00)


def transitions(path, rows):
    for (_, prev), (_, target) in zip(path, path[1:-1]):
        yield prev, target, rows[prev].count(target)


def validate(data, locations, pin):
    check(truth(data, locations) == EXPECTED[pin], "truth")


def audit(root, site, locate, offsets, rows, faults):
    pnl = (root / "td/design.pnl").read_text()
    image = pins.payload((root / "td/design.bit").read_bytes())
    check("location "+site.replace("z", "_")+";" in pnl, "placement")
    occupied = set(locate(site))
    stats, entries, paths = Counter(), [], {}
    for block in pnl.split("\n\tnet ")[1:]:
        name = block.splitlines()[0].strip()
        if name == "_al_n0":
            continue
        check(name in {p+"_dup_1" for p in "abcdy"} and name not in paths, "net")
        section = block.split("\n\t\troute\n\t\t{\n")[1].split("\n\t\t}")[0]
        path = [(a.replace(".", "_", 1), b.replace(".", "_", 1))
                for a, b in re.findall(r"^\s*([^,\s]+),([^;\s]+);$", section, re.M)]
        check(len(path) == len(section.splitlines()), "path length")
        paths[name] = path
        declarations = {}
        for listing in re.findall(r"feedthroughs\s*\{([^}]*)\}", block):
            for line in listing.strip().splitlines():
                tile, z, pin, index, output, lane = re.fullmatch(
                    r"(x\d+y\d+)_([0-3])\(([abcd])([01])\.(fx?)([01])\)", line.strip()).groups()
                check(index == lane, "lane")
                n = str(int(z)*2 + int(lane))
                key = (tile+"_"+pin+n, tile+"_"+output+n)
                check(key not in declarations, "duplicate declaration")
                family = "G" if output == "fx" else "F"
                declarations[key] = tile, z, pin, family+lane
        for previous, dst, count in transitions(path, rows):
            stats[count] += 1
            if count:
                check((previous, dst) not in declarations, "double interpretation")
                if count == 1 and "removed_hop" not in faults:
                    reduced = dict(rows)
                    reduced[previous] = tuple(k for k in rows[previous] if k != dst)
                    check((previous, dst, 0) in set(transitions(path, reduced)), "undetected removal")
                    faults.append("removed_hop")
                continue
            check((previous, dst) in declarations, "missing feedthrough")
            tile, z, pin, table = declarations.pop((previous, dst))
            if table == "F0" and z in "01":
                addresses = locate(tile+"z"+z)
            else:
                shift = locate(tile+"z0")[0] - locate("x1y56z0")[0]
                addresses = [n+shift for n in offsets["z"+z+"_"+table]]
            check(not occupied.intersection(addresses), "conflicting table")
            occupied.update(addresses)
            word = truth(image, addresses)
            good = word == EXPECTED[pin]
            if good and "wrong_input" not in faults:
                reject("truth", validate, image, addresses, "b" if pin == "a" else "a")
                changed = list(image)
                i, bit = divmod(addresses[0], 3904)
                frame = bytearray(changed[i])
                frame[bit//8] ^= 128 >> (bit%8)
                changed[i] = bytes(frame)
                reject("truth", validate, changed, addresses, pin)
                validate(image, addresses, pin)
                faults.extend(["wrong_input", "altered_row"])
            entries.append(dict(kind="M" if z in "01" else "L", pin=pin, field=table,
                                observed=f"{word:04x}", expected=f"{EXPECTED[pin]:04x}", matched=good))
        check(not declarations, "unused declaration")
    check(len(paths) == 5, "all data paths")
    return stats, entries, paths


def main():
    _, _, _, pads, fabric = pins.controls()
    extend(fabric)
    locate = predict.predictor(pads)
    offsets = json.loads(Path("/fields.json").read_text())
    pairs, faults, total = [], [], Counter()
    for group, site, order, first, inverse in samples():
        ordinary = audit(first, site, locate, offsets, fabric[1], faults)
        other = audit(inverse, site, locate, offsets, fabric[1], faults)
        check(ordinary == other, "pair changed")
        stats, entries, _ = ordinary
        total.update(stats)
        pairs.append(dict(group=group, site=site, pads=order, multiplicities=dict(stats), tables=entries))
    print(json.dumps(dict(pairs=pairs, multiplicities=dict(total), faults=faults), indent=2))


if __name__ == "__main__":
    main()
