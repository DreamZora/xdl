"""Drive a queued serial transmitter with three different line-rate constraints."""
from experiments.stage5.runner import edit
from experiments.stage7c.oracle import FIFO, TOP, schedule

POINTS = (("exact", 5, 5), ("exact", 12, 4), ("exact", 80, 10),
          ("floor", 13, 4), ("ceil", 13, 4))


def clocks(policy, hz, baud):
    """Choose a symbol length using inequalities, not the candidate operators."""
    n = 1
    while (n + 1) * baud <= hz:
        n += 1
    if policy == "exact" and n * baud != hz:
        raise ValueError("inexact")
    if policy == "floor" and n * baud > hz:
        raise ValueError("zero cycles")
    return n + int(policy == "ceil" and n * baud < hz)


def vectors(div):
    rows = []
    for scenario in ("frames", "reset"):
        reference = schedule(scenario, div)
        for inputs, (ready, tx, new_ready, new_tx) in zip(
                reference.inputs, reference.expected, strict=True):
            row = dict(inputs=inputs, expect=dict(ready_in=new_ready, tx=new_tx))
            if rows:
                row["before"] = dict(ready_in=ready, tx=tx) if ready is not None else rows[-1]["expect"]
            rows.append(row)
    return rows


def sources(divider=None):
    text = TOP.read_text()
    if divider is not None:
        text = edit(text, "DIV: pos = 3", "CLK_HZ: pos = 12, BAUD: pos = 4")
        text = edit(text, "    const STOP", f"    const DIV = {divider}\n    const STOP")
    return {"UartTx.xdl": text, "Fifo2.xdl": FIFO.read_text()}


def baseline(policy, hz, baud):
    if policy == "exact":
        return sources("exact_div(CLK_HZ, BAUD)"), dict(CLK_HZ=hz, BAUD=baud)
    return sources(), dict(DIV=clocks(policy, hz, baud))
