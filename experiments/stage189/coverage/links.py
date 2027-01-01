"""Trace one delivered GateMate graph back to configuration fields in Peppercorn."""
from array import array
from collections import defaultdict
from mmap import ACCESS_READ, mmap
from struct import Struct, unpack_from

from .cells import bounds


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def selector(flags, words, glb0):
    # Decode the 112-byte tile rather than replaying device construction.
    # Each result is (timing names, direction to a composite owner, label).
    if not words:
        require(flags == 1 << 31, "expected a fixed inverting step")
        return (), -1, "SB_SML.invert"
    addresses = [w >> 1 for w in words]
    base = addresses[0]
    require(addresses == list(range(base, base + len(words))), "non-contiguous selector")
    value = sum((word & 1) << i for i, word in enumerate(words))
    pos = base % 896
    if len(words) == 1:
        require(flags & 0x7fffffff == 0, "unexpected measured single-bit step")
        if 512 <= pos < 752:
            return (), 1, "SB_DRIVE"
        require(pos < 320, ("unknown unmeasured switch", pos))
        return (), 0, "IOES"
    if pos < 512:
        if len(words) == 2:
            plane = 9 + ((pos - 438) % 48) // 8
            keys = (f"om_x1_y1_p{plane}_d{value}",)
        else:
            byte, bit = divmod((pos - 320) % 48, 8)
            require(bit in (0, 3), ("IM field", pos))
            plane = byte * 2 + 1 + bit // 3
            keys = tuple(f"im_x1_y1_p{plane}_d{value}_path{i}" for i in (1, 2))
    else:
        if pos >= 752:
            plane, bit = divmod(pos - 752, 12)
            output = (0, 3, 5, 7, 9).index(bit)
            xy = 2
        else:
            pair, bit = divmod(pos - 512, 40)
            second = bit >= 24
            plane = pair * 2 + second
            output = (bit - 24 * second) // 3
            xy = 1
        if value == 0 and output:
            keys = ("del_sb_cpe",)
        else:
            keys = (f"sb_del_t1_x{xy}_y{xy}_p{plane+1}_d{output}_s{value}",)
        if glb0:
            require(value == 7 and xy == 1, "invalid global network injection")
            keys = ("del_GLBOUT_sb_big", *keys)
    return keys, 0, "+".join(keys)


def switches(data, device, layouts, worst):
    wanted = defaultdict(set)
    for layout in layouts:
        for hops in layout["routes"].values():
            for wire, ordinal in hops:
                wanted[wire].add(ordinal)
    clocks = {s["pins"]["O"] for s in device["sites"] if s["kind"] == "clock"}
    require(len(clocks) == 1, "expected shared GLB0")
    header = Struct("<4I")
    counts = array("I", [0]) * device["wires"]
    result, ioes = {}, {}
    with (data / "switches.bin").open("rb") as f, mmap(f.fileno(), 0, access=ACCESS_READ) as raw:
        offset = 0
        while offset < len(raw):
            wire, dest, flags, n = header.unpack_from(raw, offset)
            offset += header.size
            if wire in wanted:
                index = counts[wire]
                counts[wire] += 1
                if index in wanted[wire]:
                    words = unpack_from(f"<{n}I", raw, offset)
                    keys, step, label = selector(flags, words, wire in clocks)
                    # The frozen cost table uses the last columns, not the
                    # six-sample envelope. Compare the original convention.
                    stored = sum(max(worst[key].rise.max, worst[key].fall.max) for key in keys)
                    require(stored == flags & 0x7fffffff,
                            ("incorrect timing class", wire, index, label, flags, stored))
                    result[wire, index] = dest, keys, step, label
                    if label == "IOES":
                        ioes[wire, index] = words[0]
            offset += n * 4
        require(offset == len(raw) and len(result) == sum(map(len, wanted.values())),
                "missing or truncated selected switch")
    return result, ioes


def resolve(hops, edges, table):
    """Reconstruct series bounds. Each structural charge needs a local owner."""
    delay = [0, 0]
    gaps = []
    paid = set()
    for index, hop in enumerate(hops):
        _, keys, step, label = edges[hop]
        if step:
            owner = index + step
            require(0 <= owner < len(hops) and owner not in paid and edges[hops[owner]][1],
                    ("unresolved composite switch", hop, label))
            paid.add(owner)
            continue
        if not keys:
            gaps.append([hop, label])
        for key in keys:
            pair = bounds(table, key)
            if pair is None:
                gaps.append([hop, key])
            else:
                delay = [a + b for a, b in zip(delay, pair, strict=True)]
    if not hops:  # GLBOUT.GLB0 and RAM.CLOCK1 are aliased in schema 1.
        gaps.append([None, "shared conductor without characterized tap"])
    return (None if gaps else delay), gaps


def trace(layout, sites, cells, edges):
    incoming = {}
    drivers = {}
    for i, cell in enumerate(cells):
        for pin, net in cell["outputs"].items():
            drivers[net] = i, pin
    for net, tree in layout["routes"].items():
        for pair in tree:
            hop = tuple(pair)
            dest = edges[hop][0]
            require(dest not in incoming, ("multiple physical drivers", dest))
            incoming[dest] = int(net), hop
    routes = []
    for i, cell in enumerate(cells):
        for pin, net in cell["inputs"].items():
            source, output = drivers[net]
            start, cursor = sites[source]["pins"][output], sites[i]["pins"][pin]
            hops = []
            while cursor != start:
                owner, hop = incoming[cursor]
                require(owner == net and len(hops) < len(incoming), ("route owner or cycle", net, cursor))
                hops.append(hop)
                cursor = hop[0]
            routes.append({"from": source, "from_pin": output, "to": i, "to_pin": pin,
                           "hops": hops[::-1]})
    return routes
