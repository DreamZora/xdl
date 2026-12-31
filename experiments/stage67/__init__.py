"""Independent edge calendar and irreversible effects, one outstanding ticket."""
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
from random import Random
from types import SimpleNamespace

from xumi_tools.coverage import require

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1]/"examples/stage67/Recovery.xum"
DUT = SimpleNamespace(top="Recovery",
                      inputs=dict.fromkeys("tx_clk rx_clk tx_rst rx_rst offer freeze take lost give_up".split(), 1),
                      outputs=dict(ready=1, safe=1, serial=3, effect=1, total=3, uncertain=1, abandoned=1))
MODES = {1: "retain", 2: "drain", 3: "abandon"}


@dataclass
class Calendar:
    """A four-phase exchange visits each of 13 positions, or waits in doubt."""
    mode: int
    pos: int = 0
    issued: int = 0
    applied: int = 0

    def outputs(self, i):
        return dict(ready=int(self.pos == 0 and not i["freeze"]),
                    safe=int(self.pos == 0 and i["freeze"]),
                    serial=self.issued % 8, total=self.applied % 8,
                    uncertain=int(self.pos == -1),
                    effect=int(self.pos == 4 and i["take"] and not i["lost"]),
                    abandoned=int(self.pos == -1 and self.mode == 3 and i["give_up"] and not i["lost"]))

    def advance(self, i):
        tx, rx = i["tx_clk"], i["rx_clk"]
        if i["tx_rst"] and i["rx_rst"] and tx and rx:
            self.pos = self.issued = self.applied = 0
            return
        p = self.pos
        if p == 0:
            if tx and i["offer"] and not i["freeze"]:
                self.pos, self.issued = 1, self.issued + 1
        elif p == -1:
            if rx and self.outputs(i)["abandoned"]:
                self.pos = 6
        elif p in (3, 4, 5) and rx and i["lost"]:
            # Loss between visibility and publication. Preparation is volatile.
            self.pos = (5 if p == 5 else 3) if self.mode == 1 else -1
        elif p == 4:
            if rx and i["take"]:
                self.applied += 1
                self.pos = 5
        elif (tx if p in (6, 7, 8, 12, 13) else rx):
            # Two observations followed by a response in each direction.
            self.pos = (p + 1) % 14


def vectors(mode):
    cal, rng = Calendar(mode), Random(6700)
    events, losses = [], Counter()

    def tick(*, tx=1, rx=1, offer=0, freeze=0, take=1, lost=0, give_up=0, reset=0):
        i = dict(tx_clk=0, rx_clk=0, tx_rst=reset, rx_rst=reset, offer=offer,
                 freeze=freeze, take=take, lost=lost, give_up=give_up)
        events.append((i, cal.outputs(i) if events else None))
        active = dict(i, tx_clk=tx, rx_clk=rx)
        if lost and rx:
            losses[str(cal.pos)] += 1
        cal.advance(active)
        events.extend([(active, cal.outputs(active)), (active, cal.outputs(active)), (i, cal.outputs(i))])

    def flush():
        for _ in range(16):
            if not cal.pos:
                return
            tick(freeze=1, give_up=1)
        raise ValueError("no recovery")

    tick(reset=1, take=0)
    # Planned stops. Freeze before and after every position, including wrap.
    for n in range(42):
        tick(offer=1)
        for _ in range(n % 13):
            tick()
        for _ in range(3):
            tick(tx=n % 2, rx=1 - n % 2, freeze=1, offer=1)
        flush()
        tick(freeze=1, lost=1, offer=1)
        tick(freeze=1)
    # A continuous trace with stalls, simultaneous edges and backpressure.
    for _ in range(1000):
        tx, rx, offer, freeze, take, lost, give_up = rng.choices((0, 1), weights=(1, 3), k=7)
        freeze = 1 - freeze
        tick(tx=tx, rx=rx, offer=offer, freeze=freeze, take=take, give_up=give_up,
             lost=int(not lost and (mode != 2 or (freeze and not cal.pos))))
    flush()
    # All positions receive a real loss edge. MODE 2 fails closed on early loss.
    for p in range(1, 14):
        tick(offer=1)
        for _ in range(p-1):
            tick()
        require(cal.pos == p, "wrong injection phase")
        tick(tx=0, lost=1, give_up=1)
        tick(tx=0, lost=1, give_up=1)
        for _ in range(4):
            tick(tx=0)
        for _ in range(6):
            tick(rx=0, give_up=1)
        if cal.pos == -1 and mode == 2:
            for _ in range(20):
                tick(offer=1, give_up=1)
            require(cal.pos == -1, "unexpected unfreeze")
            tick(reset=1, take=0)
        else:
            flush()
    # Lead to the ninth ticket with identical history, differing only in take.
    for already in (0, 1):
        tick(reset=1, take=0)
        for _ in range(8):
            tick(offer=1)
            flush()
        tick(offer=1)
        for _ in range(3):
            tick(tx=0)
        tick(tx=0, take=already)
        tick(tx=0, lost=1)
        for _ in range(3):
            tick(take=1)
        for _ in range(16):
            tick(give_up=1)
        require(cal.pos == (-1 if mode == 2 else 0), "incorrect ambiguous outcome")
    return events, dict(sorted(losses.items()))


def ledger(events, rows):
    """Use only sampled ports. Keep a non-wrapping ticket across ambiguous outcomes."""
    tickets = []
    active = None
    effects = issued = 0
    counts = Counter()
    for base in range(0, len(events), 4):
        event = base + 2
        i, _ = events[base+1]
        before, after = rows[base], rows[base+1]
        tx, rx = i["tx_clk"], i["rx_clk"]
        if i["tx_rst"] and i["rx_rst"]:
            if active is not None:
                require(active["uncertain"] and not active["closed"], "silently flushed a live operation")
                active = None
            effects = issued = 0
            continue
        if tx and i["offer"] and before["ready"]:
            require(active is None, "slot reused while pending")
            issued += 1
            counts["serial_wraps"] += issued % 8 == 0
            active = dict(id=len(tickets)+1, accepted=event, effect=None, uncertain=None,
                          abandoned=None, closed=None)
            tickets.append(active)
        for port in ("effect", "abandoned"):
            if rx and before[port]:
                require(active and not active[port] and not i["lost"], f"illegal {port} at {event}")
                active[port] = event
                if port == "effect":
                    require(not active["uncertain"] and not active["abandoned"], "replayed unknown operation")
                    effects += 1
                    counts["total_wraps"] += effects % 8 == 0
                else:
                    require(i["give_up"] and active["uncertain"], "no authorization")
        require(after["serial"] == issued % 8 and after["total"] == effects % 8, "observer disagrees")
        if after["uncertain"]:
            require(active and not active["abandoned"], "unknown idle slot")
            active["uncertain"] = active["uncertain"] or event
        if active and (after["safe"] or after["ready"]):
            require(active["abandoned"] if active["uncertain"] else active["effect"], "premature release")
            active["closed"] = event
            active = None
    require(not active or active["uncertain"], "unfinished transaction")
    for row in tickets:
        if row["uncertain"]:
            kind = "abandoned" if row["abandoned"] else "blocked"
            counts[kind + ("_after" if row["effect"] else "_before")] += 1
        else:
            counts["completed"] += 1
    return tickets, dict(counts, accepted=len(tickets), applied=sum(bool(t["effect"]) for t in tickets))


def lines(rows):
    return "".join(json.dumps(row, sort_keys=True, separators=(",", ":"))+"\n" for row in rows)
