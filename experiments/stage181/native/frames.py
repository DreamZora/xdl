"""Decode the single-die CCGM1A1 frame subset for the independent graph audit.

Frame layout follows Peppercorn libgm Bitstream.cpp and Die.cpp. The companion
gmunpack run verifies CRCs; this reader checks order, sizes and addressing.
"""

from pathlib import Path


_TILES = 82 * 66 * 112
_RAM_CONFIG = 4 * 8 * 27
_RAM_DATA = 4 * 8 * 5120
_DIE = _TILES + _RAM_CONFIG + _RAM_DATA

_PATH, _SPLL, _PLL = 0xD9, 0xDD, 0xC1
_LXLYS, _RXRYS, _DLCU = 0xC8, 0xCE, 0xCA
_ACLCU, _FRAM, _STATUS = 0xC9, 0xD2, 0xDB


class _Frames:
    def __init__(self, raw):
        self.raw = raw
        self.pos = 0

    def require(self, condition, message):
        if not condition:
            raise ValueError(f"CCGM1A1 frame at byte {self.pos:#x}: {message}")

    def take(self, size):
        end = self.pos + size
        self.require(end <= len(self.raw), "truncated frame")
        data = self.raw[self.pos:end]
        self.pos = end
        return data

    def next_is(self, opcode):
        return self.pos < len(self.raw) and self.raw[self.pos] == opcode

    def command(self, opcode, size=None):
        self.require(self.next_is(opcode), f"expected opcode {opcode:#x}")
        self.pos += 1
        length = int.from_bytes(self.take(2 if opcode == _FRAM else 1), "big")
        self.require(size is None or size == length, f"bad length {length} for {opcode:#x}")
        self.take(2)  # header CRC
        data = self.take(length)
        self.take(2)  # payload CRC
        if opcode in (_PATH, _STATUS):
            self.require(self.take(9) == bytes(4) + b"\x33" + bytes(4), "missing EXECUTE")
        elif opcode == _PLL:
            self.require(self.take(12) == bytes(12), "bad PLL padding")
        return data

    def ram_index(self):
        x, y = self.command(_RXRYS, 2)
        self.require(x < 4 and y < 8, f"out-of-range RAM ({x}, {y})")
        return y * 4 + x


def _rams(frames, packed):
    blocks = []
    while frames.next_is(_RXRYS):
        index = frames.ram_index()
        frames.require(not blocks or index < blocks[-1], "RAM order or duplicate")
        blocks.append(index)
        control = frames.command(_DLCU, 27)
        frames.require(any(control), "empty RAM configuration")
        start = _TILES + index * 27
        packed[start:start + 27] = control

    payloads = {}
    if blocks:
        frames.require(frames.command(_STATUS, 1) == b"\x20", "expected FILL_RAM")
        for index in blocks:
            frames.require(frames.ram_index() == index, "RAM initialization order")
            frames.require(frames.command(_ACLCU, 2) == bytes(2), "nonzero RAM offset")
            start = _TILES + _RAM_CONFIG + index * 5120
            payload = frames.command(_FRAM, 5120)
            packed[start:start + 5120] = payload
            payloads[index % 4, index // 4] = payload
        frames.require(frames.command(_STATUS, 1) == bytes(1), "expected end of FILL_RAM")
    return payloads


def _tiles(frames, packed):
    # Routing/edge data precedes CPE data. A second, shorter write to the
    # same tile replaces only the prefix; its routing bytes remain live.
    previous = (0, -1)
    while frames.next_is(_LXLYS):
        x, y = frames.command(_LXLYS, 2)
        frames.require(x < 82 and y < 66, f"out-of-range tile ({x}, {y})")
        data = frames.command(_DLCU)
        frames.require(len(data) <= 112 and any(data), "invalid latch payload")
        interior = 0 < x < 81 and 0 < y < 65
        cpe = interior and len(data) <= 40
        if interior and not cpe:
            frames.require(not any(data[:40]), "CPE configured during routing")
        index = y * 82 + x
        key = (int(cpe), index)
        frames.require(key > previous, f"out-of-order or duplicate tile ({x}, {y})")
        previous = key
        start = index * 112
        packed[start:start + len(data)] = data


def unpack(image: Path):
    """Check the command sequence and preserve FRAM payloads, including all-zero frames."""
    frames = _Frames(image.read_bytes())
    packed = bytearray(_DIE + 22)
    frames.require(frames.command(_PATH, 1) == b"\x10", "expected single-die PROGRAM")
    frames.require(frames.command(_SPLL, 1) == b"\x80", "unsupported PLL select")
    pll = frames.command(_PLL, 24)
    frames.require(pll[:12] == bytes(12), "unsupported PLL configuration")
    packed[_DIE:_DIE + 12] = pll[12:]  # die_cfg[96:108]: CLKIN and GLBOUT

    payloads = _rams(frames, packed)
    _tiles(frames, packed)

    status = frames.command(_STATUS)
    early_done = status == b"\x01"
    if early_done:
        status = frames.command(_STATUS, 12)
    frames.require(len(status) == 12 and status[:2] == b"\x13\x1f", "bad final status")
    frames.require(early_done == bool(status[2] & 8), "BANK_CFG/DONE mismatch")
    frames.require(frames.pos == len(frames.raw), "trailing commands")
    packed[_DIE + 12:] = status[2:]  # die_cfg[110:120], without controller flags

    return packed, payloads


def config_bits(image: Path) -> bytearray:
    """Return one byte per physical bit, LSB first within each payload byte."""
    packed, _ = unpack(image)
    bits = bytearray(len(packed) * 8)
    for bit in range(8):
        lookup = bytes((value >> bit) & 1 for value in range(256))
        bits[bit::8] = packed.translate(lookup)
    return bits
