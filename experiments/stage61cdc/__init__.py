"""Independent transaction-level calendar for the dual-clock EventMeter."""
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1] / "examples/stage61"
DUT = SimpleNamespace(top="EventMeter",
                      inputs=dict(tx_clk=1, rx_clk=1, tx_rst=1, rx_rst=1, offer=1, take=1),
                      outputs=dict(ready=1, pending=1, sent=3, received=3))


def calendar():
    """Separate data setup from simultaneous edges and include both stopped levels."""
    def slot(tx, rx, offer, take, tx_rst=0, rx_rst=0):
        def drive(a, b):
            return dict(tx_clk=a, rx_clk=b, tx_rst=tx_rst, rx_rst=rx_rst, offer=offer, take=take)
        return (drive(0, 0), drive(tx, rx), drive(tx, rx), drive(0, 0))

    yield from slot(1, 0, 1, 1, 1, 1)
    yield from slot(0, 1, 1, 1, 1, 1)
    yield from slot(1, 1, 1, 1, 0, 1)
    # The first accepted event survives a stopped receiver. No second credit.
    for _ in range(8):
        yield from slot(1, 0, 1, 1)
    for _ in range(7):
        yield from slot(0, 1, 1, 0)
    for _ in range(9):
        yield from slot(0, 1, 1, 1)
    for _ in range(14):
        yield from slot(1, 1, 1, 1)
    for tx_period, rx_period in [(2, 5), (5, 2), (3, 7)]:
        for tick in range(1024):
            tx = int(tick % tx_period == 0)
            rx = int(tick % rx_period == 0)
            yield from slot(tx, rx, int(tick % 17 < 13), int(tick % 19 >= 5))
    for _ in range(6):
        yield from slot(1, 1, 0, 1)
    # Only drain then clear. An independent mid-flight reset has no contract.
    yield from slot(1, 1, 1, 1, 1, 1)
    yield from slot(1, 1, 0, 1)


def reference():
    """Model a single token and its return credit, with no toggles or copied RTL."""
    counts, events = Counter(), []
    phase, sent, received = "idle", None, None
    prev_tx = prev_rx = 0
    for row in calendar():
        tx = row["tx_clk"] and not prev_tx
        rx = row["rx_clk"] and not prev_rx
        prev_tx, prev_rx = row["tx_clk"], row["rx_clk"]
        counts["both"] += int(tx and rx)
        if tx and row["tx_rst"]:
            if phase != "idle" or sent != received:
                raise ValueError("reset must follow drain")
            sent = 0
        if rx and row["rx_rst"]:
            received = 0
        tx = tx and not row["tx_rst"]
        rx = rx and not row["rx_rst"]
        if tx and row["offer"] and phase != "idle":
            counts["busy"] += 1
        if phase == "idle" and tx and row["offer"]:
            phase = "outbound"
            sent += 1
            counts["accepted"] += 1
            counts["simultaneous_accept"] += int(bool(rx))
        elif phase == "outbound" and rx:
            phase = "sampled"
        elif phase == "sampled" and rx:
            phase = "visible"
        elif phase == "visible" and rx:
            if row["take"]:
                phase = "returning"
                received += 1
                counts["delivered"] += 1
                counts["simultaneous_delivery"] += int(bool(tx))
            else:
                counts["blocked"] += 1
        elif phase == "returning" and tx:
            phase = "return_sampled"
        elif phase == "return_sampled" and tx:
            phase = "idle"
            counts["credits"] += 1
        if sent is not None and received is not None:
            if sent - received != int(phase in ("outbound", "sampled", "visible")):
                raise ValueError("inconsistent outstanding event")
        outputs = dict(ready=None if sent is None else int(phase == "idle"),
                       pending=None if received is None else int(phase == "visible"),
                       sent=None if sent is None else sent % 8,
                       received=None if received is None else received % 8)
        events.append((row, outputs))
    return events, dict(counts)
