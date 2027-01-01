"""Independent shipment ledger. No generated files, HDL or compiler output as inputs."""
from collections import deque
from dataclasses import dataclass
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
INPUTS = dict(belt_clk=1, gate_clk=1, belt_rst=1, gate_rst=1, valid=2, last=2,
              tag_a=4, tag_b=4, mass_a=8, mass_b=8, tare_a=8, tare_b=8, take=1)
OUTPUTS = dict(ready=2, grant=2, active=1, at_end=1, ticket=4, amount=8,
               peak=8, posted=1, count=4)
CASES = {"gross": (2, 5), "net": (5, 2)}


@dataclass(frozen=True)
class Parcel:
    ticket: int
    mass: int
    tare: int
    last: int

    def charge(self, net):
        return max(0, self.mass - self.tare) if net else self.mass


EMPTY = Parcel(0, 0, 0, 0)


class Ledger:
    """Use independent local edge ordinals for wire arrival and returned credit."""

    def __init__(self, net):
        self.net = net
        self.belt = self.gate = self.credit = self.visible = 0
        self.first, self.locked = 0, None
        self.staging = deque()
        self.crossing = None
        self.amounts = []
        self.published = []
        self.audited = 0

    def pins(self, offers):
        order = [self.locked] if self.locked is not None else [self.first, 1-self.first]
        lane = next((i for i in order if offers[i]), None)
        grant = 0 if lane is None else 1 << lane
        room = len(self.staging) < 2 or self.belt >= self.credit and not self.crossing
        selected = self.crossing if self.gate >= self.visible else None
        return dict(ready=grant if room else 0, grant=grant, active=int(bool(selected)),
                    at_end=(selected or EMPTY).last, ticket=(selected or EMPTY).ticket,
                    amount=(selected or EMPTY).charge(self.net),
                    peak=self.published[-1] if self.published else 0,
                    posted=int(len(self.published) != self.audited), count=self.audited % 16)

    def step(self, offers, tx, rx, take, before):
        self.belt += tx
        self.gate += rx
        # Whether an older parcel can leave staging is decided before this
        # instant. Neither a same-edge new offer nor a receipt can change it.
        if tx and self.staging and not self.crossing and self.belt > self.credit:
            self.crossing = self.staging.popleft()
            self.visible = self.gate + 3
        if tx and before["grant"]:
            lane = before["grant"] - 1
            self.locked = lane
            if before["ready"]:
                item = offers[lane]
                self.staging.append(item)
                if item.last:
                    self.first, self.locked = 1-lane, None
        if rx:
            self.audited = len(self.published)
            if take and before["active"]:
                item = self.crossing
                self.crossing = None
                self.credit = self.belt + 2
                self.amounts.append(item.charge(self.net))
                if item.last:
                    self.published.append(max(self.amounts))
                    self.amounts.clear()


def suite(name):
    """One directed prefix then asynchronous traffic, pauses, cancellation and drain."""
    tx_period, rx_period = CASES[name]
    rows = []
    ledger = Ledger(name == "net")

    def cycle(a=None, b=None, *, tx=True, rx=True, take=True, reset=False):
        offers = [a, b]
        valid = int(a is not None) + 2*int(b is not None)
        a = a or EMPTY
        b = b or EMPTY
        before = ledger.pins(offers)
        pins = dict(belt_rst=int(reset), gate_rst=int(reset), valid=valid,
                    last=a.last + 2*b.last, tag_a=a.ticket, tag_b=b.ticket,
                    mass_a=a.mass, mass_b=b.mass, tare_a=a.tare, tare_b=b.tare, take=int(take))
        view = before if rows else dict.fromkeys(OUTPUTS) | {"grant": 0, "ready": 0}
        rows.append(dict(inputs=dict(belt_clk=0, gate_clk=0, **pins), expect=view))
        if reset:
            ledger.__init__(name == "net")
        else:
            ledger.step(offers, tx, rx, take, before)
        rows.append(dict(inputs=dict(belt_clk=int(tx), gate_clk=int(rx), **pins),
                         expect=ledger.pins(offers)))
        return before

    # The first transfer is deliberately non-final. The other belt must
    # not steal the gap, even though it already offers a final parcel.
    cycle(reset=True)
    other = Parcel(9, 3, 3, 1)
    cycle(Parcel(1, 61, 9, 0), other)
    cycle(None, other)
    cycle(Parcel(2, 255, 121, 1), other)
    cycle(None, other)
    for i in range(28):
        cycle(take=i not in (1, 2, 8, 9, 10))

    # Stop the consumer with all three slots occupied, then discard work.
    for i in range(3):
        cycle(Parcel(i+3, 16+i, 1, 1), rx=False, take=False)
    cycle(reset=True, take=False)

    streams = [deque([
        Parcel(1, 7, 11, 0), Parcel(2, 3, 0, 1),
        Parcel(3, 19, 20, 1), Parcel(4, 175, 9, 0),
        Parcel(5, 61, 8, 0), Parcel(6, 222, 11, 1)]),
        deque([Parcel(7, 140, 4, 1), Parcel(8, 241, 53, 0),
               Parcel(9, 8, 0, 1), Parcel(10, 220, 91, 1)])]
    first_valid = [0, 0]
    delivered = 0
    holds = {1: 4, 4: 3, 9: 5}
    for t in range(1, 550):
        tx = t % tx_period == 0 and not 36 <= t <= 53
        rx = t % rx_period == 0 and not 11 <= t <= 28
        if not (tx or rx):
            continue
        offers = [q[0] if q and t >= start else None
                  for q, start in zip(streams, first_valid, strict=True)]
        # Stall length advances only on a destination opportunity, never
        # merely because the global calendar or the other clock advanced.
        blocked = holds.get(delivered, 0) > 0
        before = cycle(*offers, tx=tx, rx=rx, take=not blocked)
        if tx and before["ready"]:
            lane = before["ready"] - 1
            item = streams[lane].popleft()
            if not item.last:
                first_valid[lane] = t + tx_period*3
        if rx and before["active"]:
            if blocked:
                holds[delivered] -= 1
            else:
                delivered += 1
        if delivered == 10:
            break
    for _ in range(5):
        cycle()
    return rows


def encoded(rows):
    return "".join(json.dumps(row, separators=(",", ":"))+"\n" for row in rows)


if __name__ == "__main__":
    # Prepare reproducible fixtures, without invoking any compiler or verifier.
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    for key in CASES:
        with (args.directory / f"{key}.jsonl").open("x", encoding="utf-8") as out:
            out.write(encoded(suite(key)))
