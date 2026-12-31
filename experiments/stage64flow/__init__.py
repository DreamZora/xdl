"""Independent numbered tokens and a transaction calendar for BufferedMeter."""
from collections import Counter, deque
import json
from pathlib import Path
from types import SimpleNamespace

from xumi_tools.coverage import require

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1] / "examples/stage64"
SOURCES = [PROJECT / "BufferedMeter.xum", PROJECT / "EventQueue.xum",
           PROJECT.parent / "stage61/Toggle.xum"]
DUT = SimpleNamespace(top="BufferedMeter",
                      inputs=dict(tx_clk=1, rx_clk=1, tx_rst=1, rx_rst=1, offer=1, take=1),
                      outputs=dict(ready=1, pending=1, sent=3, received=3, queued=2))


def calendar():
    def slot(tx, rx, offer, take, tx_rst=0, rx_rst=0):
        for a, b in ((0, 0), (tx, rx), (tx, rx), (0, 0)):
            yield dict(tx_clk=a, rx_clk=b, offer=offer, take=take, tx_rst=tx_rst, rx_rst=rx_rst)

    # Sample each reset on a different edge. Then release the transmitter first.
    yield from slot(1, 0, 1, 1, 1, 1)
    yield from slot(0, 1, 1, 1, 1, 1)
    yield from slot(1, 1, 1, 1, 0, 1)
    # Fill the queue behind one outstanding request, hold then resume each side.
    for _ in range(8):
        yield from slot(1, 0, 1, 1)
    for _ in range(8):
        yield from slot(0, 1, 1, 0)
    for _ in range(4):
        yield from slot(0, 1, 1, 1)
    for _ in range(24):
        yield from slot(1, 1, 0, 1)

    # Cancel after each step from the first acceptance to the credit's return.
    for steps in range(1, 8):
        for _ in range(steps):
            yield from slot(1, 1, 1, 1)
        # Both resets are asserted together. One side can still be stopped.
        first_tx = steps % 2
        yield from slot(first_tx, 1-first_tx, 1, 1, 1, 1)
        yield from slot(1-first_tx, first_tx, 1, 1, 1, 1)
        yield from slot(1, 1, 0, 1, first_tx, 1-first_tx)
        for _ in range(6):
            yield from slot(1, 1, 0, 1)

    # Force full and pop with a concurrent offer, then vary the clock ratio.
    for _ in range(21):
        yield from slot(1, 1, 1, 1)
    for tx_period, rx_period in ((2, 5), (5, 2), (3, 7)):
        for tick in range(1024):
            yield from slot(int(tick % tx_period == 0), int(tick % rx_period == 0),
                            int(tick % 17 < 13), int(tick % 19 >= 5))
    for _ in range(32):
        yield from slot(1, 1, 0, 1)


def reference():
    """One token may be travelling. A credit blocks the next launch until returned."""
    stats, events = Counter(), []
    queue = deque()
    sampled = set()
    phase, flight = "idle", None
    sent = received = 0
    outputs = {key: None for key in DUT.outputs}
    prev_tx = prev_rx = 0
    for row in calendar():
        tx = bool(row["tx_clk"] and not prev_tx)
        rx = bool(row["rx_clk"] and not prev_rx)
        prev_tx, prev_rx = row["tx_clk"], row["rx_clk"]
        stats["both"] += tx and rx
        stats["tx_edges"] += tx
        stats["rx_edges"] += rx
        if row["tx_rst"] and row["rx_rst"]:
            # Do not clear an observable until its own domain samples reset.
            was_ready = len(sampled) == 2
            if tx:
                sampled.add("tx")
                outputs.update(ready=1, sent=0, queued=0)
            if rx:
                sampled.add("rx")
                outputs.update(pending=0, received=0)
            if len(sampled) == 2 and not was_ready:
                stats["cancel_" + phase] += 1
                stats["cancel_queued"] += len(queue)
                stats["cancel_flight"] += flight is not None
                stats["cancel_credit"] += phase in ("returning", "return_sampled")
                queue.clear()
                sent = received = 0
                phase, flight = "idle", None
            events.append((row, outputs.copy()))
            continue
        if sampled:
            require(len(sampled) == 2, "both domains must sample reset")
            sampled.clear()
        tx = tx and not row["tx_rst"]
        rx = rx and not row["rx_rst"]
        accept = tx and row["offer"] and len(queue) < 3
        launch = tx and bool(queue) and phase == "idle"
        stats["full_pop_refused"] += launch and len(queue) == 3 and row["offer"]
        stats["blocked_offer"] += tx and row["offer"] and len(queue) == 3
        stats["push_pop"] += accept and launch
        stats["empty_push"] += accept and not queue
        stats["rx_stopped"] += tx and not rx and phase == "outbound"
        stats["tx_stopped"] += rx and not tx and phase == "returning"
        if launch:
            phase, flight = "outbound", queue.popleft()
            stats["launches"] += 1
        elif rx and phase == "outbound":
            phase = "sampled"
        elif rx and phase == "sampled":
            phase = "visible"
        elif rx and phase == "visible":
            if row["take"]:
                received += 1
                require(flight == received, "lost or duplicated token")
                phase, flight = "returning", None
                stats["delivered"] += 1
                stats["simultaneous_delivery"] += tx
                stats["receive_wraps"] += received % 8 == 0
            else:
                stats["blocked_take"] += 1
        elif tx and phase == "returning":
            phase = "return_sampled"
        elif tx and phase == "return_sampled":
            phase = "idle"
            stats["credits"] += 1
        if accept:
            sent += 1
            queue.append(sent)
            stats["accepted"] += 1
            stats["simultaneous_accept"] += rx
            stats["send_wraps"] += sent % 8 == 0
        require(sent - received == len(queue) + int(flight is not None), "unbalanced tokens")
        outputs = dict(ready=int(len(queue) < 3), pending=int(phase == "visible"),
                       sent=sent % 8, received=received % 8, queued=len(queue))
        events.append((row, outputs.copy()))
    require(not queue and phase == "idle" and not sampled, "incomplete drain")
    return events, dict(stats)


def export(work, events):
    """Export the logical part of a replay plan. The mapper supplies its cell inventory."""

    plan = dict(format="xumi-replay-v1", top=DUT.top, inputs=DUT.inputs, outputs=DUT.outputs,
                clocks=dict(tx_clk="rising", rx_clk="rising"), warmup=0, events=len(events), links=[])
    (work / "contract.json").write_text(json.dumps(plan, indent=2) + "\n")
    (work / "vectors.jsonl").write_text("".join(
        json.dumps(dict(inputs=i, expect=o)) + "\n" for i, o in events))
