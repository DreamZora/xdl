"""Look for supposedly destination-owned fields that switch while that target is absent."""
from collections import Counter, defaultdict
from pathlib import Path
import json

from frames import check, parse
from separate import WIDTH


def stable_candidates(groups, pending, observed, locate):
    """Reject unstable ownership before checking overlap between tile instances."""
    active = defaultdict(set)
    for name, sources in observed.items():
        for rows in sources.values():
            for design, xy, _ in rows:
                active[design, xy].add(name)
    rejected = set()
    anchors = {(x,y): locate(f"x{x}y{y}z0")[0] for x in range(1,40) for y in range(1,71) if x%8}
    # For each tile, pack just the requested bits. A change is allowed
    # only at destinations actually named in that tile.
    from separate import extract
    from itertools import groupby
    blocks, masks = [], {}
    occupied = defaultdict(int)
    shift = 0
    for _, group in groupby(enumerate(sorted({d for _, d, _ in pending})), lambda pair: pair[1]-pair[0]):
        section = [v for _, v in group]
        blocks.append((section[0], len(section)))
        for offset in reversed(section):
            masks[offset] = 1 << shift
            shift += 1
    for name, offset, _ in pending:
        occupied[name] |= masks[offset]
    always_high = dict(occupied)
    ever_high = defaultdict(int)
    for design in groups["training"]:
        raw = b"".join(parse((Path("/images")/design).read_bytes(), design.split("/")[0]))
        for xy, anchor in anchors.items():
            current = active.get((design, xy), ())
            values = extract(raw, anchor, blocks)
            for name, mask in occupied.items():
                if name not in current:
                    always_high[name] &= values
                    ever_high[name] |= values & mask
    retained = []
    for name, offset, values in pending:
        if (ever_high[name] ^ always_high[name]) & masks[offset]:
            rejected.add((name,offset))
        else:
            retained.append((name,offset,values))
    return retained, len(rejected)


def measure(groups, extra, observed, locate):
    anchors = {(x,y): locate(f"x{x}y{y}z0")[0] for x in range(1,40) for y in range(1,71) if x%8}
    selected = defaultdict(set)
    for name, sources in observed.items():
        for src, rows in sources.items():
            for design, point, _ in rows:
                selected[(design, point)].add(name)
    # Get idle counts over all 2,450 placements, not just active slices.
    affected = defaultdict(Counter)
    used = Counter()
    high = Counter()
    offsets = sorted({d for _, d, _ in extra})
    indexes = {delta:i for i,delta in enumerate(offsets)}
    check(len(indexes) == len(extra), "field alias")
    positions = {key: [(base+delta)//8 for delta in offsets] for key,base in anchors.items()}
    flags = {key: [1 << (7-(base+delta)%8) for delta in offsets] for key,base in anchors.items()}
    owners = {d:name for name,d,_ in extra}
    by_destination = defaultdict(list)
    for name,d,_ in extra:
        by_destination[name].append(d)
    count = 0
    for design in groups["training"]:
        data = b"".join(parse((Path("/images")/design).read_bytes(), design.split("/")[0]))
        check(len(data)*8 == WIDTH*1259, "payload")
        for xy in anchors:
            count += 1
            active = selected.get((design,xy),set())
            used.update(active)
            for delta, pos, flag in zip(offsets, positions[xy], flags[xy], strict=True):
                if data[pos] & flag and owners[delta] not in active:
                    high[delta] += 1
                    affected[delta].update(active)
    stats = Counter()
    summary = {}
    conflicts = {}
    for name, deltas in by_destination.items():
        bits = []
        for i, delta in enumerate(deltas):
            idle = count-used[name]
            check(0 <= high[delta] <= idle, "idle population")
            if high[delta] not in (0, idle):
                stats["varied"] += 1
                bits.append(i)
                conflicts[delta] = dict(name=name, idle=idle, high=high[delta],
                                        also_active=affected[delta].most_common(10))
            else:
                stats["stable"] += 1
        if bits:
            summary[name] = dict(unstable=len(bits), total=len(deltas))
            if name in ("a3","w1beg2","w6beg0"):
                summary[name]["columns"] = sorted(sorted(deltas).index(deltas[i]) for i in bits)
    with Path("/model/idle.json").open("x") as out:
        json.dump(conflicts, out)
    return dict(positions=count, bits=stats, by_destination=summary)
