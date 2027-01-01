"""Reader for IceStorm's published text chip database; no design inputs."""

import math
import struct
from functools import cache

from .layout import Layout


# LC_i positions in order of the I3:I0 truth table address.
TRUTH = (4, 14, 15, 5, 6, 16, 17, 7, 3, 13, 12, 2, 1, 11, 10, 0)


def sections(stream):
    header = None
    for line in stream:
        if not line.strip() or line.startswith("#"):
            continue
        if line.startswith("."):
            if header:
                yield header, rows
            header, rows = line[1:].split(), []
        else:
            if not header:
                raise ValueError("missing database section header")
            rows.append(line.split())
    if header:
        yield header, rows


@cache
def coordinate(token):
    row, column = token[1:-1].split("[")
    return int(row), int(column)


def timing_table(path):
    # Conservative rounded-up estimates for switches only, not a STA model.
    delays = {}
    with path.open(encoding="ascii") as stream:
        for line in stream:
            terms = line.split()
            if terms[:1] == ["CELL"]:
                cell = terms[1]
            elif terms[:3] == ["IOPATH", "I", "O"]:
                values = [value.split(":")[-1] for value in terms[3:5]]
                if "*" not in values:
                    delays[cell] = math.ceil(max(map(float, values)))
    return delays


def switch_type(source, dest):
    if dest.startswith(("sp4_", "span4_")):
        if source.startswith(("sp12_", "span12_")):
            return "Sp12to4"
        if source.startswith("span4_"):
            return "IoSpan4Mux"
        return "Span4Mux_h4" if "_h_" in dest else "Span4Mux_v4"
    if dest.startswith(("sp12_", "span12_")):
        return "Span12Mux_h12" if "_h_" in dest else "Span12Mux_v12"
    if dest.startswith("local_"):
        return "LocalMux"
    if dest in ("lutff_global/clk", "ram/RCLK", "ram/WCLK"):
        return "ClkMux"
    if dest in ("lutff_global/s_r", "ram/RE", "ram/WE"):
        return "SRMux"
    if dest in ("lutff_global/cen", "ram/RCLKE", "ram/WCLKE"):
        return "CEMux"
    if dest.startswith(("ram/MASK_", "ram/RADDR_", "ram/WADDR_", "ram/WDATA_")):
        return "InMux"
    if dest.startswith("lutff_") and "/in_" in dest:
        return "InMux"
    if dest.startswith("io_") and "/D_OUT_" in dest:
        return "IoInMux"
    return None


class Database:
    def __init__(self, path, device, package, delays, switches):
        self.device = device
        self.pads = {}
        self.ieren = {}
        self.globals = {}
        self.colbuf = set()
        self.tiles = {}
        self.extra = []
        self.widths = {}
        self.fields = {}
        self.wires = {}
        self.names = []
        self.switches = 0

        with path.open(encoding="ascii") as stream:
            for header, rows in sections(stream):
                kind, *args = header
                if kind == "device":
                    if args[0] != device:
                        raise ValueError(f"expected {device}, found {args[0]}")
                    self.width, height, self.count = map(int, args[1:])
                elif kind == "pins" and args[0] == package:
                    self.pads = {pin: tuple(map(int, pos)) for pin, *pos in rows}
                elif kind == "gbufpin":
                    for *pos, network in rows:
                        self.globals[tuple(map(int, pos))] = int(network)
                elif kind == "ieren":
                    for row in rows:
                        self.ieren[tuple(map(int, row[:3]))] = tuple(map(int, row[3:]))
                elif kind == "colbuf":
                    self.colbuf = {(int(x), int(y)) for x, y, *_ in rows}
                elif kind.endswith("_tile"):
                    self.tiles[tuple(map(int, args))] = kind.removesuffix("_tile")
                elif kind.endswith("_tile_bits"):
                    tile = kind.removesuffix("_tile_bits")
                    self.widths[tile] = int(args[0])
                    self.fields[tile] = {name: list(map(coordinate, bits))
                                         for name, *bits in rows}
                elif kind == "extra_cell" and args[-1] == "MAC16":
                    fields = {name: (int(x), int(y), wire) for name, x, y, wire in rows}
                    self.extra.append((*map(int, args[:-1]), args[-1], fields))
                elif kind == "extra_bits":
                    self.layout = Layout(device, self.width, height, self.tiles, self.widths)
                    self.pad_bits = {name: self.layout.cram(*map(int, xyz))
                                     for name, *xyz in rows}
                elif kind == "net":
                    self.wire(int(args[0]), rows)
                elif kind in ("buffer", "routing"):
                    self.connect(switches, delays, args, rows)
        if len(self.names) != self.count or not self.switches:
            raise ValueError("incomplete wire or switch list")

    def wire(self, index, rows):
        if index != len(self.names):
            raise ValueError(f"non-contiguous wire {index}")
        # Several names on adjacent tiles can denote one conductor. Retain
        # all site aliases, but only one representative name for cost lookup.
        label = rows[0][2]
        for x, y, name in rows:
            if name.startswith(("io_", "lutff_", "ram/", "mult/", "glb_netwk_")):
                self.wires[int(x), int(y), name] = index
                label = name
        self.names.append(label)

    def connect(self, switches, delays, args, rows):
        x, y, dest = map(int, args[:3])
        addresses = [2 * self.layout.address(x, y, *coordinate(bit)) for bit in args[3:]]
        count = len(addresses)
        record = struct.Struct(f"<{4 + count}I")
        for values, source in rows:
            src = int(source)
            if src == dest:  # A single conductor cannot be a useful switch.
                continue
            delay = delays.get(switch_type(self.names[src], self.names[dest]), 0)
            # Both .buffer and .routing sections enumerate directed arcs.
            # A second direction needs its own entry, never infer one.
            settings = [addr + int(value) for addr, value in zip(addresses, values, strict=True)]
            switches.write(record.pack(src, dest, delay, count, *settings))
            self.switches += 1

    def resource(self, x, y, z=0):
        return 8 * (y * self.width + x) + z

    def bit(self, x, y, name, index=0):
        row, column = self.fields[self.tiles[x, y]][name][index]
        return self.layout.address(x, y, row, column)

    def bram(self, x, y, addr, bit):
        return self.layout.bram(x, y, addr, bit)

    def cascade(self, x, y, z):
        # In IPCON and DSP tiles the cascade copies input 2.
        tile = self.tiles[x, y]
        unit = "IPCON" if tile == "ipcon" else f"MULT{tile[-1]}"
        yield self.bit(x, y, f"Cascade.{unit}_LC0{z}_inmux02_5")
        for i, index in enumerate(TRUTH):
            if i & 4:
                yield self.bit(x, y, f"LC_{z}", index)

    def defaults(self):
        # Column controls are physical repeaters, independent of the
        # selected drivers. Enable the eight trunks in each actual segment.
        for x, y in self.colbuf:
            for n in range(8):
                yield self.bit(x, y, f"ColBufCtrl.glb_netwk_{n}")
        if self.device == "1k":
            for x, y, z in self.ieren.values():
                yield self.bit(x, y, f"IoCtrl.IE_{z}")
        for (x, y), tile in self.tiles.items():
            if self.device == "1k" and tile == "ramb":
                yield self.bit(x, y, "RamConfig.PowerUp")
            if tile.startswith(("ipcon", "dsp")) and (x, y) != (25, 14):
                for z in range(8):
                    yield from self.cascade(x, y, z)
