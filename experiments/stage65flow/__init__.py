"""Independent numbered events and clock-edge calendars for a retained link."""
from collections import Counter, deque
from dataclasses import dataclass
import json
from pathlib import Path
from types import SimpleNamespace

from xumi_tools.coverage import require

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1] / "examples/stage65"
SOURCES = [PROJECT / "RestartMeter.xum", PROJECT / "RestartFence.xum",
           PROJECT.parent / "stage64/EventQueue.xum", PROJECT.parent / "stage61/Toggle.xum"]
DUT = SimpleNamespace(top="RestartMeter",
                      inputs=dict(tx_clk=1, rx_clk=1, tx_rst=1, rx_rst=1, offer=1, take=1,
                                  tx_restart=1, rx_restart=1),
                      outputs=dict(ready=1, pending=1, sent=3, received=3, queued=2, tx_busy=1, rx_busy=1))


@dataclass
class Roundtrip:
    """Time one complete request and release by counting active local/remote edges.

    A request must travel two remote edges, then spend one edge generating a
    response. The response travels two local edges. Withdrawal takes the same
    route. A new launch during withdrawal needs a fresh request after release.
    """
    step: int = 0
    repeat: bool = False

    @property
    def blocking_peer(self):
        return 3 <= self.step <= 9

    def edge(self, local, remote, restart, counts):
        if self.step in (0, 12):  # Idle or waiting to issue a deferred restart.
            if local and (restart or self.step == 12):
                counts["reissued" if self.step == 12 else "issued"] += 1
                self.step = 1
            return
        if local and restart:
            if self.step >= 7:
                counts["deferred"] += 1
                self.repeat = True
            else:
                counts["merged"] += 1
        if self.step in (1, 2, 3, 7, 8, 9):
            # Two samples of request level and one edge to reflect it.
            if not remote:
                counts["wait_peer"] += local
                return
        elif not local or (self.step == 6 and restart):
            return
        if self.step == 11:
            self.step = 12 if self.repeat else 0
            self.repeat = False
            counts["completed"] += 1
        else:
            self.step += 1


def calendar():
    """One slot has at most one rising edge in each domain."""
    def step(offer=0, take=1, restart="", tx=1, rx=1, cold=False):
        return dict(tx_clk=tx, rx_clk=rx, tx_rst=int(cold), rx_rst=int(cold),
                    offer=offer, take=take, tx_restart=int("t" in restart), rx_restart=int("r" in restart))

    def drain(n=48):
        for _ in range(n):
            yield step()

    yield step(tx=1, rx=0, cold=True)
    yield step(tx=0, rx=1, cold=True)
    # Probe both physical toggle phases after all credits have returned.
    for side in ("t", "r", "tr"):
        for _ in (1, 2):
            yield step(offer=1)
            yield from drain(9)
            yield step(restart=side)
            yield from drain(15)

    # Interrupt each stage of a transfer: waiting, outgoing, visible,
    # delivered but credit still returning, and the drained state.
    for side in ("t", "r", "tr"):
        for completed_edges in range(1, 8):
            yield step(offer=1)
            yield from drain(completed_edges - 1)
            yield step(restart=side)
            yield from drain(24)

    # Request again while the acknowledgement is going away. Include
    # pulses coincident with the final local sample of the response.
    for side in ("t", "r", "tr"):
        for offset in range(7, 12):
            for i in range(24):
                yield step(offer=1, restart=side if i in (0, offset) else "")
            yield from drain()

    # Full queue, one visible but blocked transfer, remote clock stopped.
    for side in ("t", "r"):
        for _ in range(6):
            yield step(offer=1, take=0)
        for i in range(20):
            yield step(offer=1, take=0, restart=side if i < 3 else "",
                       tx=int(side == "t"), rx=int(side == "r"))
        for i in range(32):
            yield step(offer=1, restart=side if i in (4, 5, 12) else "")
        yield from drain()

    # Keep restart levels stable until the local domain samples them.
    for tx, rx in ((2, 5), (5, 2), (3, 7)):
        for i in range(2048):
            restart = "t" if i % 131 < 2*tx else ""
            if i % 197 < 2*rx:
                restart += "r"
            yield step(int(i % 11 < 8), int(i % 17 >= 6), restart,
                       tx=int(i % tx == 0), rx=int(i % rx == 0))
    yield from drain(80)


@dataclass
class Ticket:
    number: int
    accepted: int
    launched: int = 0
    delivered: int = 0
    credited: int = 0


def reference():
    """Only the local counters reset. Source IDs and credits are never reset."""
    tx_fence, rx_fence = Roundtrip(), Roundtrip()
    counts, tx_counts, rx_counts, interruptions = Counter(), Counter(), Counter(), Counter()
    events, tickets, queue = [], [], deque()
    phase, current = "idle", None
    sent = received = None
    deliveries = 0
    for slot in calendar():
        tx, rx = slot["tx_clk"], slot["rx_clk"]
        ts, rs = slot["tx_restart"], slot["rx_restart"]

        def sample(a, b):
            row = dict(slot, tx_clk=a, rx_clk=b)
            busy_tx = int(bool(ts or tx_fence.step or rx_fence.blocking_peer))
            busy_rx = int(bool(rs or rx_fence.step or tx_fence.blocking_peer))
            after = dict(ready=None, pending=None, sent=sent, received=received,
                         queued=None, tx_busy=None, rx_busy=None)
            if sent is not None:
                after.update(tx_busy=busy_tx, ready=int(not busy_tx and len(queue) < 3), queued=len(queue))
            if received is not None:
                after.update(rx_busy=busy_rx, pending=int(not busy_rx and phase == "visible"))
            events.append((row, after))
            return after

        before = sample(0, 0)
        n = len(events) + 1
        counts["both"] += tx and rx
        counts["tx_edges"] += tx
        counts["rx_edges"] += rx
        if slot["tx_rst"] and slot["rx_rst"]:
            require(not tickets and not ts and not rs, "cold reset restricted to startup")
            if tx:
                sent = 0
            if rx:
                received = 0
        else:
            require(sent is not None and received is not None, "incomplete cold startup")
            accept = tx and slot["offer"] and before["ready"]
            launch = tx and not before["tx_busy"] and queue and phase == "idle"
            take = rx and slot["take"] and before["pending"]
            if (tx and ts) or (rx and rs):
                side = ("t" if tx and ts else "") + ("r" if rx and rs else "")
                interruptions[side + "_" + phase] += 1
                if not queue and phase == "idle":
                    interruptions[side + "_drained_" + ("odd" if deliveries % 2 else "even")] += 1
                counts["full_restart"] += len(queue) == 3
            counts["tx_paused"] += tx and before["tx_busy"] and slot["offer"]
            counts["rx_paused"] += rx and before["rx_busy"] and slot["take"] and phase == "visible"
            counts["full_denied"] += tx and not before["tx_busy"] and slot["offer"] and len(queue) == 3
            counts["backpressure"] += rx and before["pending"] and not slot["take"]
            if tx and ts:
                sent = 0
            if rx and rs:
                received = 0
            # With simultaneous edges a token launched now is not sampled
            # until a later receive edge. The same rule applies to credits.
            if launch:
                current = queue.popleft()
                current.launched = n
                phase = "outbound"
            elif rx and phase == "outbound":
                phase = "sampled"
            elif rx and phase == "sampled":
                phase = "visible"
            elif take:
                deliveries += 1
                require(current.number == deliveries and current.delivered == 0, f"wrong delivery at {n}")
                current.delivered = n
                received = (received + 1) % 8
                phase = "returning"
            elif tx and phase == "returning":
                phase = "credited_sample"
            elif tx and phase == "credited_sample":
                current.credited = n
                current = None
                phase = "idle"
            if accept:
                sent = (sent + 1) % 8
                tickets.append(Ticket(len(tickets)+1, n))
                queue.append(tickets[-1])
            require(len(tickets) - deliveries == len(queue) + int(phase in ("outbound", "sampled", "visible")),
                    f"unbalanced numbered tokens at {n}")
            tx_fence.edge(tx, rx, ts, tx_counts)
            rx_fence.edge(rx, tx, rs, rx_counts)
        sample(tx, rx)
        sample(tx, rx)
        sample(0, 0)
    require(not queue and phase == "idle" and not tx_fence.step and not rx_fence.step, "did not finish")
    require(len(tickets) == deliveries and all(
        t.accepted < t.launched < t.delivered < t.credited for t in tickets), "missing or extra transfer")
    return events, dict(counts=counts, interrupts=interruptions, tx=tx_counts, rx=rx_counts,
                        accepted=len(tickets), delivered=deliveries, tickets=[vars(t) for t in tickets])


def export(work, events):
    plan = dict(format="xumi-replay-v1", top=DUT.top, inputs=DUT.inputs, outputs=DUT.outputs,
                clocks=dict(tx_clk="rising", rx_clk="rising"), warmup=0, events=len(events), links=[])
    (work / "contract.json").write_text(json.dumps(plan, indent=2) + "\n")
    (work / "vectors.jsonl").write_text("".join(
        json.dumps(dict(inputs=i, expect=o)) + "\n" for i, o in events))
