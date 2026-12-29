"""Pair accepted event IDs and timestamps in order, independently of RTL state encoding."""

from collections import Counter
from types import SimpleNamespace

from experiments.stage8c import Design
from experiments.stage8c.oracle import Crossing
from experiments.rtl_map.audit import require

DATA = dict(valid_a=1, data_a=8, valid_b=1, data_b=8, tag_valid=1, tag_data=5)
RESULT = dict(ready_a=1, ready_b=1, tag_ready=1, offered=1, encoded=14)
LOG = SimpleNamespace(
    top="event_log", name="event_log",
    inputs=dict(tx_clk=1, rx_clk=1, rst=1, **DATA, consume=1),
    outputs=dict(**RESULT, room=1, present=1, head=14, logged=14),
)


class Front:
    def __init__(self):
        self.last = "b"
        self.locked = None
        self.event, self.tag = None, None

    def observe(self, pins, room):
        sources = [key for key in "ab" if pins["valid_" + key]]
        winner = self.locked or next((s for s in sources if s != self.last), self.last)
        pair = self.event is not None and self.tag is not None
        accept = pair and room
        empty = self.event is None or accept
        value = self.event * 32 + self.tag if pair else 0
        return dict(ready_a=int(empty and (not sources or winner == "a")),
                    ready_b=int(empty and (not sources or winner == "b")),
                    tag_ready=int(self.tag is None or accept), offered=int(pair), encoded=value)

    def advance(self, pins, before, room):
        if before["offered"] and room:
            self.event, self.tag = None, None
        if pins["tag_valid"] and before["tag_ready"]:
            self.tag = pins["tag_data"]
        if not (pins["valid_a"] or pins["valid_b"]):
            return
        if not (before["ready_a"] or before["ready_b"]):
            # A new contender must not displace an already stalled source.
            if not self.locked and pins["valid_a"] != pins["valid_b"]:
                self.locked = "a" if pins["valid_a"] else "b"
            return
        self.last = "b" if before["ready_b"] else "a"
        self.locked = None
        self.event = (256 if self.last == "b" else 0) + pins["data_" + self.last]


def calendar():
    fifo = Crossing(Design("AsyncFifo", 14, 4))
    rows, ingress = [], []
    observed = Counter()
    event_ids, tags, written, delivered = [], [], [], []
    offers = [0, 0, 0]
    serial = 0
    logged = 0
    front = Front()

    def show(pins):
        queue = fifo.outputs()
        result = front.observe(pins, queue["ready_in"])
        if fifo.src_edges < 3:
            result.update(ready_a=0, ready_b=0, tag_ready=0)
        return dict(result, room=queue["ready_in"], present=queue["valid_out"],
                    head=queue["data_out"], logged=logged)

    def step(pins, old=None):
        # Invert the RX clock for the falling-edge oracle to sample rising edges.
        if old is None:
            old = show(pins)
        fifo.step(clk_src=pins["tx_clk"], clk_dst=1 - pins["rx_clk"],
                  rst_n=1 - pins["rst"], valid_in=old["offered"], data_in=old["encoded"],
                  ready_out=pins["consume"])
        rows.append((pins, show(pins)))

    def cold():
        nonlocal logged, front
        observed["cancelled_fifo"] += len(fifo.queued)
        observed["cancelled_event"] += int(front.event is not None)
        observed["cancelled_tag"] += int(front.tag is not None)
        require(delivered == written[:len(delivered)], "misdelivered suffix")
        require(list(fifo.queued) == written[len(delivered):], "lost transactions before reset")
        require(len(event_ids) == len(written) + (front.event is not None), "bad event count")
        require(len(tags) == len(written) + (front.tag is not None), "bad tag count")
        for log in (event_ids, tags, written, delivered):
            log.clear()
        logged = 0
        offers[:] = [0, 0, 0]
        idle = dict.fromkeys(LOG.inputs, 0)
        old = front.observe(idle, 0)
        front = Front()
        step(idle | dict(rst=1))
        step(idle)
        ingress.append((dict.fromkeys(DATA, 0) | dict(room=0, rst=1), front.observe(idle, 0), old))

    def tick(tx, rx, issue, consume):
        nonlocal logged, serial
        for i in range(3):
            if not offers[i] and issue[i]:
                serial += 1
                offers[i] = (serial % 31) + 1 if i == 2 else (serial % 255) + 1
        a, b, tag = offers
        pins = dict(tx_clk=0, rx_clk=0, rst=0, consume=consume, data_a=a, data_b=b,
                    tag_data=tag, valid_a=int(bool(a)), valid_b=int(bool(b)), tag_valid=int(bool(tag)))
        step(pins)
        before = rows[-1][1]
        if rx and consume and before["present"]:
            logged = before["head"]
            require(logged == written[len(delivered)], "unexpected record")
            delivered.append(logged)
            observed["logged"] += 1
        active = tx and fifo.src_edges >= 3
        if active and before["offered"] and before["room"]:
            n = len(written)
            record = 32 * event_ids[n] + tags[n]
            require(before["encoded"] == record, "pair order changed")
            written.append(record)
            observed["transferred"] += 1
        if active:
            observed["stall_pair"] += int(before["offered"] and not before["room"])
            observed["locked"] += int(front.locked is not None and bool(a and b))
            for i, key in enumerate(("ready_a", "ready_b", "tag_ready")):
                if offers[i] and before[key]:
                    observed[key] += 1
                    if i < 2:
                        event_ids.append(i * 256 + offers[i])
                    else:
                        tags.append(offers[i])
                    offers[i] = 0
            front.advance(pins, before, before["room"])
            inputs = {k: pins[k] for k in DATA} | dict(rst=0, room=before["room"])
            ingress.append((inputs, front.observe(pins, before["room"]), {k: before[k] for k in RESULT}))
        # Both domains see only old state at coincident edges.
        step(pins | dict(tx_clk=int(tx), rx_clk=int(rx)), before)
        step(pins)

    cold()
    # First three source edges cannot admit external input; keep the receiver stopped.
    for _ in range(3):
        tick(True, False, (1, 0, 1), 0)
    require(not event_ids and rows[-1][1]["ready_a"], "startup phase")
    tick(True, False, (0, 0, 0), 0)
    tick(True, False, (1, 0, 0), 0)
    tick(True, False, (0, 1, 1), 0)
    require(len(event_ids) == 1 and not written, "admit only into the local pair")
    for _ in range(12):
        tick(True, True, (1, 1, 1), 0)
    require(len(fifo.queued) == 4 and front.tag and front.event, "not full")
    cold()
    for _ in range(5):
        tick(True, True, (0, 0, 1), 1)
    require(front.tag and not front.event, "missing half pair")
    cold()
    for tx_period, rx_period in ((2, 5), (5, 2)):
        goal = len(delivered) + 48
        for t in range(1800):
            tx, rx = t % tx_period == 0, t % rx_period == 0
            if not (tx or rx):
                continue
            space = goal - len(event_ids) - sum(bool(v) for v in offers[:2])
            tick(tx, rx, (space > 0 and t % 7 < 5, space > 1 and t % 11 > 3,
                          len(tags) < goal and t % 9 > 2), int(t % 13 < 8))
            if len(delivered) == goal:
                break
        require(len(delivered) == goal and not fifo.queued and not any(offers), "incomplete drain")
    require(observed["locked"] and observed["stall_pair"], "missed stall")
    require(observed["ready_a"] + observed["ready_b"] == observed["cancelled_event"] + observed["transferred"]
            and observed["tag_ready"] == observed["cancelled_tag"] + observed["transferred"]
            and observed["transferred"] == observed["cancelled_fifo"] + observed["logged"],
            "unaccounted event, timestamp or packet")
    return rows, ingress, dict(events=len(rows), sync_samples=len(ingress), counts=dict(observed),
                               simultaneous=fifo.totals["simultaneous"],
                               simultaneous_transfer=fifo.totals["both_transfers"])
