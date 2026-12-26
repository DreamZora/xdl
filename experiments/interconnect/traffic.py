"""Open-loop pin schedules independent of the interconnect's arbitration model."""
from dataclasses import dataclass

from ..axi_lite import protocol
from .model import Fabric

# Handwritten byte ranges. No generated address map or hardware description.
MEMORY = [(0x80000000, 256), (0x80000100, 256)]
CASES = {
    "single": (1, [(0x1000, 16)], "rr"),
    "dual": (2, [*MEMORY, (0x1000, 16)], "rr"),
    "fixed": (2, [*MEMORY, (0x1000, 16)], "fixed"),
    "moved": (2, [*MEMORY, (0x2000, 16)], "rr"),
}


def _port(name, pins):
    return {f"{name}_{p}": value for p, value in pins.items()}


@dataclass(frozen=True)
class Transfer:
    owner: int
    write: bool
    addr: int
    target: int | None
    tag: int

    def request(self):
        if self.write:
            return dict(awvalid=1, awaddr=self.addr, awprot=self.tag % 8,
                        wvalid=1, wdata=0xCAFE0000 + self.tag, wstrb=self.tag % 16)
        return dict(arvalid=1, araddr=self.addr, arprot=self.tag % 8)

    def offer(self, row, *, half="", accept=1):
        ins, expected = row
        for pin, value in self.request().items():
            if pin.startswith(half):
                ins[f"m{self.owner}_{pin}"] = value
                if pin.endswith("valid"):
                    expected[f"m{self.owner}_{pin[:-5]}ready"] = accept

    def service(self, delay=0):
        """Sparse (stimulus, required pre-edge outputs) from grant to handoff."""
        yield {}, {}  # grant, with no same-edge request bypass
        channel = "b" if self.write else "r"
        ready = {channel + "ready": 1}
        code = 3 if self.target is None else (2 if self.tag % 3 == 0 else 0)
        reply = {channel + "valid": 1, channel + "resp": code}
        if not self.write:
            reply["rdata"] = 0 if self.target is None else 0xD00D0000 + self.tag
        if self.target is not None:
            port = f"s{self.target}"
            beats = {"ar": delay}
            if self.write:
                # Both halves start together. Alternate which one is stalled.
                aw, w = (0, delay) if self.tag % 2 else (delay, 0)
                beats = {"aw": aw, "w": w}
            for i in range(delay + 1):
                take = {ch+"ready": 1 for ch, end in beats.items() if i == end}
                active = tuple(ch for ch, end in beats.items() if i <= end)
                offer = {p: v for p, v in self.request().items() if p.startswith(active)}
                yield _port(port, take), _port(port, offer)
            for i in range(delay + 1):
                yield _port(port, reply if i == delay else {}), _port(port, ready)
        master = f"m{self.owner}"
        for i in range(delay + 1):
            yield _port(master, ready if i == delay else {}), _port(master, reply)


def _directed(name):
    masters, windows, _ = CASES[name]
    device = len(windows) - 1
    base = 0x2000 if name == "moved" else 0x1000
    left = Transfer(0, True, base, device, 1)
    right = Transfer(1, True, base + 4, device, 2)
    # Cancel an unpaired AW and a W (from different masters), a partially
    # forwarded write, then a read whose upstream response is already valid.
    yield {"rst": 1}, {}
    first = {}, {}
    left.offer(first, half="aw")
    if masters == 2:
        right.offer(first, half="w")
    yield first
    yield {}, {}
    for tx, edges in ((left, 3), (Transfer(0, False, base, device, 3), 8)):
        yield {"rst": 1, "m0_rready": 1}, {}
        request = {}, {}
        tx.offer(request)
        yield request
        yield from list(tx.service(delay=2))[:edges]
    yield {"rst": 1, "m0_rready": 1}, {}

    for aw, w in (("aw", "w"), ("w", "aw")):
        early, late = ({}, {}), ({}, {})
        left.offer(early, half=aw)
        left.offer(late, half=w)
        if masters == 2:
            right.offer(early, half=w)
            right.offer(late, half=aw)
        yield early
        yield {}, {}
        yield late
        yield from left.service(delay=2)
        if masters == 2:
            yield from right.service(delay=2)

    # A missing W must not block an unrelated request. Offer it only
    # after a backpressured DECERR has reached the original requester.
    yield {"rst": 1}, {}
    miss = Transfer(masters-1, False, 0xFFFFFFFC, None, 3)
    request = {}, {}
    left.offer(request, half="aw")
    miss.offer(request)
    yield request
    yield from miss.service(delay=5)
    request = {}, {}
    left.offer(request, half="w")
    yield request
    yield from left.service(delay=2)

    # These are literal routing expectations. Include the last byte, one
    # past the end, the ROM/RAM seam, and both old and relocated MMIO.
    cases = [(0, None), (0xFFFFFFFF, None), (base-1, None), (base, device),
             (base+15, device), (base+16, None), (0x1000 if name == "moved" else 0x2000, None)]
    if masters == 2:
        cases.extend([(0x7FFFFFFF, None), (0x80000000, 0), (0x800000FF, 0),
                      (0x80000100, 1), (0x800001FF, 1), (0x80000200, None)])
    for i, (addr, target) in enumerate(cases):
        for write in (False, True):
            tx = Transfer((i + write) % masters, write, addr, target, i + 1)
            request = {}, {}
            tx.offer(request)
            yield request
            yield from tx.service()


def _competition(name):
    """Same address, both directions, no gap between eligible grants."""
    masters, windows, policy = CASES[name]
    addr = 0x2000 if name == "moved" else 0x1000
    # Handwritten service order: an unlimited supply at m0 can starve m1
    # under fixed priority. Stop after three read/write pairs to drain both.
    order = [(0, False), (0, True)] * 3
    if masters == 2:
        other = [(1, False), (1, True)] * 3
        if policy == "fixed":
            order += other
        else:
            order = [t for pair in zip(order, other) for t in pair]

    wave = [({"rst": 1}, {}), ({}, {})]
    available = {}
    for i, key in enumerate(order):
        tx = Transfer(*key, addr, len(windows)-1, i+1)
        first, accept = available.get(key, (1, 1))
        # Present each subsequent request immediately following the previous
        # acceptance, not just on the edge when READY is predicted to return.
        for edge in range(first, accept + 1):
            tx.offer(wave[edge], accept=int(edge == accept))
        available[key] = accept + 1, len(wave) + 10
        wave.extend(tx.service(delay=2))
    wave.append(({}, {}))
    return wave, order


def _timing(rows, order, masters, policy):
    """Measure from actual accepted beats to the grant preceding target VALID."""
    accepted = {}
    waits, grants, seen = [], [], []
    issuing = False
    for n, (inputs, _, before) in enumerate(rows):
        if inputs["rst"]:
            continue
        # The first request VALID edge implies a grant on the preceding
        # clock. Tags distinguish the contenders even at identical addresses.
        target = "s0_" if masters == 1 else "s2_"
        active = any(before[target+ch+"valid"] for ch in ("aw", "w", "ar"))
        if active and not issuing:
            write = bool(before[target+"awvalid"])
            tag = before[target+("wdata" if write else "arprot")]
            who = [m for (m, w), (_, t) in accepted.items() if w == write and t == tag]
            if len(who) != 1:
                raise ValueError(f"ambiguous or invented request at competition offset {n}")
            seen.append((who[0], write))
            grants.append(n-1)
            waits.append(n-1 - accepted.pop(seen[-1])[0])
        issuing = active
        for m in range(masters):
            for write, ch in ((False, "ar"), (True, "w")):
                pin = f"m{m}_{ch}"
                if inputs[pin+"valid"] and before[pin+"ready"]:
                    # The competition segment hands off AW and W together.
                    if write and not (inputs[f"m{m}_awvalid"] and before[f"m{m}_awready"]):
                        raise ValueError(f"partial write at competition offset {n}")
                    accepted[m, write] = n, inputs[pin+("data" if write else "prot")]
    # At most two directions per master and one grant every ten clocks:
    # three for target acceptance, three for reply, three for the master's
    # handshake, then one edge to re-arbitrate. Incomplete pairs don't count.
    bound = 2 * masters * 10 if policy == "rr" else None
    if accepted or seen != order or (bound and max(waits) > bound):
        raise ValueError(f"competition incomplete or unfair: {seen} waited {waits}")
    gap = max(b-a for a, b in zip(grants, grants[1:]))
    if gap > 10:
        raise ValueError(f"grant interval exceeded: {gap}")
    return dict(order=[f"m{m}{'W' if w else 'R'}" for m, w in seen],
                max_gap=gap, waits=waits, max_wait=max(waits), rr_bound=bound)


def audit(name, rows):
    """Check routing, owners and service times without consulting model state."""
    masters, windows, policy = CASES[name]
    burst, order = _competition(name)
    schedule = [*_directed(name), *burst]
    active = {f"m{m}_{ch}valid": 0 for m in range(masters) for ch in ("r", "b")}
    active.update({f"s{s}_{pin}": 0 for s in range(len(windows))
                   for pin in ("arvalid", "awvalid", "wvalid", "rready", "bready")})
    pairs = zip(rows, schedule, strict=True)
    for n, ((inputs, _, before), (pins, expected)) in enumerate(pairs, 1):
        if inputs != dict.fromkeys(inputs, 0) | pins:
            raise ValueError(f"sample {n}: unexpected stimulus")
        if not inputs["rst"]:
            for p, v in (active | expected).items():
                if before[p] != v:
                    raise ValueError(f"sample {n} {p}: expected {v}, got {before[p]}")
    ports = {}
    for side, count in (("m", masters), ("s", len(windows))):
        for i in range(count):
            prefix = f"{side}{i}_"

            def local(pins):
                return {p.removeprefix(prefix): v for p, v in (pins or {}).items()
                        if p.startswith(prefix)}

            pins = [(dict(local(ins), rst=ins["rst"]), local(after), local(before))
                    for ins, after, before in rows]
            ports[prefix[:-1]] = protocol.check(pins, single=side == "s")
    timing = _timing(rows[-len(burst):], order, masters, policy)
    return dict(competition=timing, ports=ports, samples=len(rows))


def suite(name):
    fabric = Fabric(*CASES[name])
    idle = dict.fromkeys(fabric.inputs, 0)
    burst, _ = _competition(name)
    rows = [fabric.step(idle | pins) for pins, _ in [*_directed(name), *burst]]
    return rows, audit(name, rows)
