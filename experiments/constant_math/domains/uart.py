"""Drive a queued serial transmitter with three different line-rate constraints."""
from experiments.stage5.runner import edit
from experiments.stage7c.frozen import FIFO, TOP
from experiments.stage7c.oracle import schedule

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


def candidate(policy):
    expr = {"exact": "CLK_HZ / BAUD", "floor": "$floor_div(CLK_HZ, BAUD)",
            "ceil": "$ceil_div(CLK_HZ, BAUD)"}
    files = sources(expr[policy])
    text = edit(files["UartTx.xdl"], "bits(DIV - 1)", "$bits(DIV - 1)")
    if policy == "floor":
        # A positive baud divisor is part of this circuit, not of floor_div.
        text = edit(text, ") {\n    const DIV", ") where CLK_HZ >= BAUD {\n    const DIV")
    files["UartTx.xdl"] = text
    return files


def cases():
    for policy, hz, baud in POINTS:
        explicit, params = baseline(policy, hz, baud)
        # The first frame (00) goes low at edge 3 and stays low for
        # nine symbols. At DIV=1 readiness also changes at that edge;
        # ready_in precedes tx in the port list.
        div = clocks(policy, hz, baud)
        witness = dict(sample=3 + 9 * div, phase="after", expected=1, actual=0,
                       signal="ready_in" if div == 1 else "tx")
        yield dict(name=f"uart-{policy}-{hz}-{baud}", top="UartTx", params=dict(CLK_HZ=hz, BAUD=baud),
                   baseline_params=params, baseline=explicit, candidate=candidate(policy),
                   inputs=dict(clk=1, rst=1, valid_in=1, data_in=8), outputs=dict(ready_in=1, tx=1),
                   rows=vectors(div), witness=witness)


def fault(case):
    files = case["candidate"].copy()
    text = files["UartTx.xdl"]
    # Widen the phase when necessary: test a timing fault, not a static overflow.
    text = edit(text, "$bits(DIV - 1)", "$bits(DIV)")
    files["UartTx.xdl"] = edit(text, "phase == DIV - 1", "phase == DIV")
    return files
