"""Search for consistently discriminating selector bits on calibration images only."""
from collections import Counter, defaultdict
from itertools import combinations, groupby
import json
from pathlib import Path

from frames import check, parse
from sources import codes
import tiles


WIDTH = 3904


def window(locate, fields):
    # Deltas are relative to the same F0 anchor in any tile. Read fixed-width
    # rows from the surrounding frames and pack them for bit-parallel voting.
    start = locate("x1y56z0")[0]
    dx = abs(locate("x2y56z0")[0]-start)
    dy = abs(locate("x1y55z0")[0]-start)
    check(dx % WIDTH == 0 and 0 < dy < WIDTH, "tile pitches")
    extent = dx//WIDTH
    anchors = set().union(*(next(iter(options.values())).keys() for options in fields.values()))
    # A negative row delta can put an anchor at the opposite end of a
    # frame. Only scan the union of the actual anchor neighborhoods.
    offsets = {offset + i*WIDTH + j for offset in anchors
               for i in range(-extent, extent+1) for j in range(-dy, dy+1)}
    blocks = []
    ordered = []
    for _, run in groupby(enumerate(sorted(offsets - anchors)), lambda p: p[1]-p[0]):
        section = [offset for _, offset in run]
        blocks.append((section[0], len(section)))
        # An MSB-first record stores the highest address at bit zero.
        ordered.extend(reversed(section))
    return blocks, ordered, (1 << len(ordered))-1


def extract(data, base, blocks):
    value = 0
    shift = 0
    for delta, width in blocks:
        start = base+delta
        end = start+width
        check(0 <= start < end <= len(data)*8, "search extent")
        raw = int.from_bytes(data[start//8:(end+7)//8], "big") >> (-end % 8)
        value |= (raw & ((1 << width)-1)) << shift
        shift += width
    return value


def train(groups):
    samples = []
    _, profiles, locate, lut = tiles.derive(samples=samples)
    codes(profiles)
    check(sum(map(len, profiles.values())) == 226, "frozen scope")
    blocks, ordered, valid = window(locate, profiles)
    observations = defaultdict(lambda: defaultdict(list))
    for design_group in groups.values():
        for design in design_group:
            image = b"".join(parse((Path("/images")/design).read_bytes(), design.split("/")[0]))
            text = (Path("/plans")/design).read_text()
            for x, y, name, src in tiles.endpoints(text, profiles, Counter()):
                base = locate(f"x{x}y{y}z0")[0]
                observations[name][src].append((design, (x, y), extract(image, base, blocks)))
    for x, y, name, src, image in samples:
        base = locate(f"x{x}y{y}z0")[0]
        observations[name][src].append(("single", (x, y), extract(b"".join(image), base, blocks)))

    candidates = []
    counts = defaultdict(Counter)
    for name, options in profiles.items():
        observed = observations[name]
        check(options.keys() <= observed.keys(), "unknown code")
        active = valid
        for rows in observed.values():
            for _, _, values in rows[1:]:
                active &= ~(values ^ rows[0][2])
        pairs = [(a, b) for a, b in combinations(options, 2) if options[a] == options[b]]
        counts[name]["old_pairs"] = len(pairs)
        relevant = 0
        for a, b in pairs:
            relevant |= observed[a][0][2] ^ observed[b][0][2]
        active &= relevant
        while active:
            bottom = active & -active
            active ^= bottom
            pos = bottom.bit_length()-1
            delta = ordered[pos]
            support = [set(), set()]
            sites = [set(), set()]
            for rows in observed.values():
                for group, site, value in rows:
                    level = int(bool(value & bottom))
                    support[level].add(group)
                    sites[level].add(site)
            if min(map(len, support)) < 2 or min(map(len, sites)) < 3:
                counts[name]["weak"] += 1
                continue
            codes_by_source = {src: int(bool(observed[src][0][2] & bottom)) for src in options}
            candidates.append((name, delta, codes_by_source))
    anchors = [locate(f"x{x}y{y}z0")[0] for x in range(1, 40) for y in range(1, 71) if tiles.tile(x, y)]
    reserved = {base+offset for base in anchors for opts in profiles.values()
                for offset in next(iter(opts.values()))}
    ownership = Counter(base+delta for _, delta, _ in candidates for base in anchors)
    check(reserved.isdisjoint(lut), "prior footprint")
    accepted = []
    for name, delta, codes_by_source in candidates:
        addresses = [base+delta for base in anchors]
        if any(not 0 <= p < 1259*WIDTH or p in lut or p in reserved or ownership[p] != 1 for p in addresses):
            counts[name]["conflict"] += 1
            continue
        counts[name]["added"] += 1
        accepted.append([name, delta, sorted(codes_by_source.items())])
        for src, value in codes_by_source.items():
            profiles[name][src][delta] = value
    for name, options in profiles.items():
        counts[name]["remaining_pairs"] = sum(a == b for a, b in combinations(options.values(), 2))
    with Path("/learn/extensions.json").open("x") as f:
        json.dump(accepted, f)
    with Path("/learn/codes.json").open("xb") as f:
        f.write(Path("/learned/codes.json").read_bytes())
    return dict(fields=len(accepted), totals=sum(counts.values(), Counter()), destinations=counts)


if __name__ == "__main__":
    print(json.dumps(train(json.loads(Path("/cases.json").read_bytes())), indent=2))
