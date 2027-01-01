"""Project the routing planes of the 1.15 database into directed selectors."""

from array import array
from functools import cache
from struct import Struct
from sys import intern

import die

from .layout import field, tile_xy


# Only actual fabric paths. The use of CPE subtrees, hard interconnect and
# IOSEL is fully specified by the sites, not left to the general router.
_PLANES = ("IM.", "OM.", "SB_BIG.", "SB_SML.", "SB_DRIVE.", "IOES.")
_INPUTS = {f"CPE.IN{i}": f"IM.P{i:02}.Y" for i in range(1, 9)}
_INPUTS["CPE.CLK"] = "IM.P09.Y"
_RECORDS = [Struct("<" + "I" * (4 + n)) for n in range(4)]


@cache
def _offset(name):
    """Decode a mux field once. Return offset in a tile or CPE slice."""
    kind, plane, *item = name.split(".")
    if kind == "IOES":
        return 9 * 8 + int(plane[-2:]) - 1
    p = int(plane[1:]) - 1
    pair, second = divmod(p, 2)
    if kind == "IM":
        return (40 + pair) * 8 + second * 3
    if kind == "OM":
        return (54 + p - 8) * 8 + 6
    index = 0 if item[0] == "YDIAG" else int(item[0][1:])
    if kind == "SB_BIG":
        return (64 + pair * 5 + second * 3) * 8 + index * 3
    if kind == "SB_SML":
        return (94 + pair * 3) * 8 + second * 12 + (0, 3, 5, 7, 9)[index]
    if kind == "SB_DRIVE":
        return (66 + pair * 5) * 8 + second * 4 + index - 1
    raise ValueError(f"unsupported selector {name}")


def _address(info, name):
    x, y = info.bit_x, info.bit_y
    index = info.prim_index
    offset = _offset(name)
    if name.startswith("IM."):
        offset += (index - 1) * 48
    elif name.startswith("OM."):
        if index not in (1, 4):
            raise ValueError(f"invalid OM position {index} at {x},{y}")
        offset += 48 if index == 4 else 0
    elif name.startswith("IOES."):
        offset += (index - 1) * 16
    elif name.startswith("SB_DRIVE.") and 0 < x < 81 and 0 < y < 65:
        # The enable bit for an outward driver is stored with the
        # opposite direction in the other half of its 8x8 tile.
        direction = int(name[-1])
        if direction == 1 and info.tile_x < 4:
            x += 2
            offset += 2
        elif direction == 3 and info.tile_x >= 4:
            x -= 2
            offset -= 2
        elif direction == 2 and info.tile_y < 4:
            y += 2
            offset += 2
        elif direction == 4 and info.tile_y >= 4:
            y -= 2
            offset -= 2
    return tile_xy(x, y) + offset


@cache
def _selectors(kind):
    # Collapse hard-wired connections, retaining explicit inverters on the
    # outputs of small switch boxes. Clock and GPIO taps are normalized
    # while reading inter-tile connections below.
    wires = {}
    muxes = []
    for mux in die.get_mux_connections_for_type(kind):
        if not mux.dst.startswith(_PLANES):
            continue
        if mux.visible or mux.invert:
            muxes.append(mux)
        elif mux.src.startswith("IM.") or mux.dst.endswith(".IN"):
            wires[mux.dst] = (mux.src, mux.delay)
    return muxes, wires


class Database:
    def __init__(self, device, timing):
        self.device = device
        self.timing = {key: max(row.rise.max, row.fall.max) for key, row in timing.items()}
        self.timing["del_dummy"] = 0
        self.resources = {}
        self.wires = {}
        self.count = 0
        self.switches = 0

    def resource(self, x, y, name):
        return self.resources.setdefault((x, y, name), len(self.resources))

    def wire(self, x, y, name):
        name = _INPUTS.get(name, name)
        wires = self.wires.setdefault((x, y), {})
        if name not in wires:
            wires[intern(name)] = self.count
            self.count += 1
        return wires[name]

    def alias(self, x, y, name, other):
        wire = self.wire(x, y, other)
        if self.wires[x, y].setdefault(name, wire) != wire:
            raise ValueError(f"conflicting alias at {x},{y}: {name}")

    def _links(self, connections):
        """Collect one source for each connected remote mux pin."""
        incoming = {}
        for _, nodes in connections:
            origin = nodes[0]
            if not origin.name.startswith(_PLANES + ("CPE.OUT", "IOSEL.IN", "GLBOUT.GLB0")):
                continue
            wire = self.wire(origin.x, origin.y, origin.name)
            for end in nodes[1:]:
                if not end.name.startswith(_PLANES):
                    continue
                # Dedicated edge injections replace the absent SB inputs
                # from the periphery. No short to a parallel CPE path.
                name = intern(end.name.removesuffix("_CLK").removesuffix("_IO"))
                targets = incoming.setdefault((end.x, end.y), {})
                if name in targets:
                    raise ValueError(f"multiple feeds at {end.x},{end.y}: {name}")
                targets[name] = wire, self.timing[end.delay]
        return incoming

    def write(self, output, connections):
        # Keep the raw graph identical. Only the separate timing index records
        # which structural steps are already charged in a neighboring span.
        degree = array("I")
        previous = array("Q")
        following = array("Q")
        incoming = self._links(connections)
        for y in range(-2, self.device.max_row() + 1):
            for x in range(-2, self.device.max_col() + 1):
                info = self.device.get_tile_info(x, y)
                muxes, local = _selectors(self.device.get_tile_type(x, y))
                wires = self.wires.setdefault((x, y), {})
                feeds = incoming.pop((x, y), {})
                for mux in muxes:
                    if mux.dst not in wires:
                        wires[mux.dst] = self.count
                        self.count += 1
                for pin, (source, delay) in local.items():
                    feeds[pin] = wires[source], self.timing[delay]
                addresses = {}
                for mux in muxes:
                    if mux.src in feeds:
                        wire, delay = feeds[mux.src]
                    elif mux.src in wires:
                        wire, delay = wires[mux.src], 0
                    else:
                        # No D input at this boundary, or outside the
                        # supported clock and hard-block profile.
                        continue
                    delay += self.timing[mux.delay]
                    flags = delay | (int(mux.invert) << 31)
                    if mux.visible:
                        if mux.name not in addresses:
                            addresses[mux.name] = _address(info, mux.name)
                        writes = field(addresses[mux.name], mux.bits, mux.value)
                    else:
                        writes = ()
                    dst = wires[mux.dst]
                    if wire == dst:
                        raise ValueError(f"self-loop at {x},{y} on {mux.dst}")
                    if wire >= len(degree):
                        degree.extend(array("I", [0]) * (self.count - len(degree)))
                    if delay == 0 and mux.delay == "del_dummy":
                        # Long-wire enable/phase precedes the measured span.
                        # The fixed output inverter follows an SB_SML mux.
                        if mux.dst.startswith("SB_DRIVE.") and mux.visible and len(writes) == 1:
                            following.append((wire << 32) | degree[wire])
                        elif (mux.dst.startswith("SB_SML.") and not mux.visible and mux.invert
                              and mux.src == mux.dst + "_int"):
                            previous.append((wire << 32) | degree[wire])
                    degree[wire] += 1
                    n = len(writes)
                    output.write(_RECORDS[n].pack(wire, dst, flags, n, *writes))
                    self.switches += 1

        start = 0
        for i, count in enumerate(degree):
            degree[i] = start
            start += count
        if start != self.switches or (len(previous), len(following)) != (324720, 519552):
            raise ValueError("incomplete span or fixed inversion metadata")
        return {"previous": _ranges(previous, degree), "next": _ranges(following, degree)}


def _ranges(steps, offsets):
    """Coalesce runs in the graph's source-wire and adjacency order."""
    ranges = []
    for step in sorted(steps):
        edge = offsets[step >> 32] + (step & 0xffffffff)
        if ranges and edge == ranges[-1][0] + ranges[-1][1]:
            ranges[-1][1] += 1
        else:
            ranges.append([edge, 1])
    return ranges
