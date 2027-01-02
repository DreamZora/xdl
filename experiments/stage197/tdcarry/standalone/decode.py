"""Read one EG4 main-frame projection, using only the explicit observed architecture."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
import tomllib

from frames import check, crc16, FRAMES, WIDTH

FRAME_BITS = WIDTH*8
PACKET = 2 + WIDTH + 2 + 4


def payload(raw):
    check(len(raw) == 6 + FRAMES*PACKET and raw[:6] == b"\x00\x20\xec\xf0\x04\xeb", "header")
    chunks = []
    for i in range(FRAMES):
        pos = 6 + PACKET*i
        data = raw[pos+2:pos+2+WIDTH]
        check(raw[pos:pos+2] == b"\x0f\x70" and raw[pos+PACKET-4:pos+PACKET] == bytes(4), "length or fill")
        prefix = raw[2:6] if i == 0 else b""
        check(crc16(prefix+data) == int.from_bytes(raw[pos+2+WIDTH:pos+4+WIDTH], "big"), "frame check")
        chunks.append(data)
    return b"".join(chunks)


def load():
    device = tomllib.loads(Path("/device.toml").read_text())
    check(device["schema"] == 2 and device["bits"] == FRAMES*FRAME_BITS and not device["ones"],
          "unsupported memory")
    check(device["recipe"] == dict(order="msb", crc="umts", block_length=2, frames=[
        dict(data=[236, 240, 4, 235]), dict(source=[0, WIDTH], checksum=True, zero_pad=4),
        dict(source=[FRAME_BITS, WIDTH], repeat=dict(count=FRAMES-1), reset=True, checksum=True, zero_pad=4)
    ]), "unsupported recipe")
    return device, Path("/image.bit").read_bytes()


def ports(mode):
    role = mode["role"]
    if role in ("input", "clock"):
        return [], [mode["output"]]
    if role == "output":
        return [mode["input"]], []
    if role in ("logic", "fixed"):
        return mode["inputs"], [mode["output"]]
    if role == "register":
        check("sync_reset" not in mode and "async_reset" in mode, "unsupported register")
        control = [mode[c]["pin"] for c in ("async_reset", "enable") if c in mode]
        return [mode["input"], mode["clock"], *control], [mode["output"]]
    check(role == "adder" and not mode.get("b") and "carry_in" in mode, "unsupported segment")
    check(len(mode["a"]) == len(mode["sum"]) > 0, "segment width")
    carry = [mode["carry_out"]] if "carry_out" in mode else []
    return [*mode["a"], mode["carry_in"]], [*mode["sum"], *carry]


def rows(site, mode):
    node, = mode["nodes"]
    check(node["op"] == "table" and mode["result"] == node["name"], "unsupported logic table")
    index = [mode["inputs"].index(x) for x in node["address"]]
    size = 1 << len(index)
    check(sorted(index) == list(range(len(mode["inputs"]))) and len(node["offsets"]) == size,
          "address order")
    result = []
    for i in range(size):
        physical = sum((i >> pin & 1) << k for k, pin in enumerate(index))
        result.append(site["base"] + node["offsets"][physical])
    check(len(set(result)) == size, "row alias")
    return result


@dataclass
class Cell:
    site: dict
    mode: dict
    inputs: list
    outputs: list
    truth: int | None
    addresses: list

    @property
    def role(self):
        return self.mode["role"]


class Graph:
    """Only follow compatible drivers demanded by a reached receiver."""

    def __init__(self, device, data):
        self.device = device
        self.data = data
        self.used = {}
        self.paths = {}
        self.drivers = {}
        self.pins = {}
        self.positions = set()
        self.written = {}
        self.selected = set()
        self.resources = set()
        self.wires = set(device["wires"])
        self.sources = defaultdict(list)
        self.incoming = defaultdict(list)
        self.edges = {e["name"]: e for e in device["switches"]}
        check(len(self.edges) == len(device["switches"]), "duplicate switch")
        for name, edge in self.edges.items():
            check(not edge.get("invert") and not edge.get("share"), "unsupported switch")
            check({edge["from"], edge["to"]} <= self.wires, "switch conductor")
            if self.matches(edge["writes"]):
                self.incoming[edge["to"]].append(name)
        candidates = {}
        for site in device["sites"]:
            mode = device["modes"][site["mode"]]
            i, o = ports(mode)
            check(set(i+o) == site["pins"].keys() and len(i+o) == len(site["pins"]), "site pins")
            check(set(site["pins"].values()) <= self.wires, "site conductor")
            addresses = []
            truth = None
            if mode["role"] == "logic":
                addresses = rows(site, mode)
                self.positions.update(addresses)
                truth = sum(self.bit(a) << n for n, a in enumerate(addresses))
            if mode["role"] == "fixed":
                check(len(mode["truth"]) == 1 << len(i), "truth length")
                truth = int(mode["truth"][::-1], 2)
            if not self.matches(site.get("writes", [])):
                continue
            name = site["name"]
            check(name not in candidates, "duplicate site")
            cell = candidates[name] = Cell(site, mode, i, o, truth, addresses)
            for p in o:
                self.sources[site["pins"][p]].append((name, p))
        self.trace(candidates)
        self.account()

    def bit(self, n):
        check(0 <= n < 8*len(self.data), "address")
        return (self.data[n//8] >> (7-n%8)) & 1

    def matches(self, writes):
        addresses = {w["bit"] for w in writes}
        check(len(addresses) == len(writes), "repeated write")
        self.positions.update(addresses)
        return all([self.bit(w["bit"]) == w["value"] for w in writes])

    def bind(self, name, pin, wire):
        path = []
        seen = set()
        while True:
            check(wire not in seen, "wire cycle")
            seen.add(wire)
            drivers, incoming = self.sources[wire], self.incoming[wire]
            check(len(drivers)+len(incoming) <= 1, "ambiguous predecessor")
            if drivers:
                self.paths[name, pin] = tuple(reversed(path))
                self.drivers[name, pin] = drivers[0]
                return drivers[0][0]
            check(incoming, "no predecessor")
            edge, = incoming
            path.append(edge)
            self.selected.add(edge)
            wire = self.edges[edge]["from"]

    def trace(self, candidates):
        work = [name for name, c in candidates.items() if c.role == "output"]
        check(len(work) == 1, "output pad")
        while work:
            name = work.pop()
            if name in self.used:
                continue
            cell = self.used[name] = candidates[name]
            site = cell.site
            for r in site["resources"]:
                check(r not in self.resources and r in self.device["resources"], "exclusive resource")
                self.resources.add(r)
            if "pad" in site:
                check(cell.role not in self.pins and site["pad"] not in self.pins.values(), "pad alias")
                self.pins[cell.role] = site["pad"]
            for pin in cell.inputs:
                work.append(self.bind(name, pin, site["pins"][pin]))
        check(self.pins == dict(clock="34", input="50", output="23"), "three pads")
        # A matching word alone is not evidence of usage. On this window
        # require every such switch to have at least one actual receiver.
        enabled = {edge for ids in self.incoming.values() for edge in ids}
        check(self.selected == enabled, "unresolved enabled branch")
        check(candidates.keys() == self.used.keys(), "unresolved compatible site")

    def account(self):
        def assign(addr, value):
            check(self.bit(addr) == value, "incorrect setting")
            self.written[addr] = value

        def record(writes):
            for w in writes:
                assign(w["bit"], w["value"])

        claims = Counter()
        for edge in self.selected:
            entry = self.edges[edge]
            record(entry["writes"])
            claims.update(entry.get("claims", {}))
        check(all(0 < n <= self.device["pools"][k] for k, n in claims.items()), "occupied route")
        self.claims = claims
        for cell in self.used.values():
            record(cell.site.get("writes", []))
        for group in self.device["groups"]:
            self.positions.update(m["bit"] for m in group["members"])
            if any(s in self.used for s in group["triggers"]):
                record(group["members"])
        for cell in self.used.values():
            for row, addr in enumerate(cell.addresses):
                check(addr not in self.written, "overlapping table address")
                assign(addr, cell.truth >> row & 1)
        check(all(not self.bit(n) for n in self.positions - self.written.keys()), "unused selection")
        check(sum(b.bit_count() for b in self.data) == sum(self.written.values()), "unexplained one")

    def names(self, role):
        return [name for name, c in self.used.items() if c.role == role]

    def source(self, name, pin):
        return self.drivers[name, pin][0]

    def report(self):
        return dict(sites=len(self.used), switches=len(self.selected), positions=len(self.positions),
                    written=len(self.written), assigned_ones=sum(self.written.values()),
                    unused=len(self.positions)-len(self.written),
                    resources=len(self.resources), route_claims=sum(self.claims.values()),
                    pins=self.pins, roles=Counter(c.role for c in self.used.values()),
                    receivers=len(self.paths), direct=sum(not v for v in self.paths.values()))
