"""Receive-domain capture on top of the independent 64a transaction model."""
from collections import Counter
import json
from pathlib import Path

from xumi_tools.coverage import require
from ..stage64flow import DUT, SOURCES, reference

HERE = Path(__file__).resolve().parent
INPUTS = dict(DUT.inputs, sample=16, address=8, read_en=1)
OUTPUTS = dict(DUT.outputs, observed=16, cursor=8)
DEPTH = 256
WARMUP = 5  # Until both domains have sampled their own reset.


def slots(base):
    for i in range(0, len(base), 4):
        yield "normal", base[i:i+4]

    # At the drain boundary both levels are low and the credit has returned.
    # One isolated offer per seven simultaneous edges: queue, launch, two
    # synchronizer stages, consume, two stages to return the credit.
    _, old = base[-1]
    for _ in range(DEPTH):
        for phase in range(7):
            new = dict(old, queued=int(phase == 0), pending=int(phase == 3),
                       sent=(old["sent"] + (phase == 0)) % 8,
                       received=(old["received"] + (phase == 4)) % 8)
            yield "fill", [(dict(tx_clk=c, rx_clk=c, offer=int(phase == 0), take=1,
                                 tx_rst=0, rx_rst=0), old if i == 0 else new)
                           for i, c in enumerate((0, 1, 1, 0))]
            old = new
    new = dict(sent=0, received=0, pending=0, ready=1, queued=0)
    yield "flush", [(dict(tx_clk=c, rx_clk=c, offer=0, take=1, tx_rst=1, rx_rst=1),
                     old if i == 0 else new) for i, c in enumerate((0, 1, 1, 0))]
    for _ in range(DEPTH):
        yield "sweep", [(dict(tx_clk=0, rx_clk=c, offer=0, take=0, tx_rst=0, rx_rst=0),
                         new) for c in (0, 1, 1, 0)]


def vectors():
    base, stats = reference()
    rows, counts = [], Counter()
    ram = [None] * DEPTH
    cursor = q = last = None
    sweep = 0
    retained = False
    for tick, (mode, group) in enumerate(slots(base)):
        # All three local inputs settle before either clock can rise.
        active = group[1][0]
        sample = (0x1235 + tick * 1542) & 65535
        request = bool(active["take"] and group[0][1]["pending"])
        address = 0 if last is None else last
        enable = last is not None and (tick % 5 != 0 or retained)
        if mode == "sweep":
            address, enable = sweep, True
            sweep += 1
        elif request and cursor is not None and ram[cursor] is not None:
            address, enable = cursor, True
        elif not active["rx_clk"]:
            # Deliberately exercise a changing read command while stopped.
            address, enable = tick % DEPTH, True
            counts["stopped_slots"] += 1
            counts["stopped_write_requests"] += request
        for i, (pins, result) in enumerate(group):
            if i == 1 and pins["rx_clk"]:
                if pins["rx_rst"]:
                    cursor, q = 255, 0
                    counts["reset_edges"] += 1
                    counts["reset_write_requests"] += request
                    retained = last is not None
                else:
                    if enable:
                        q = ram[address]
                        require(q is not None, "cannot compare an unwritten word across targets")
                        counts["reads"] += 1
                        counts["retained_reads"] += retained
                        retained = False
                    else:
                        counts["holds"] += 1
                    if request:
                        counts["collisions"] += enable and address == cursor
                        counts["wraps"] += cursor == 255
                        counts[mode + "_writes"] += 1
                        ram[cursor], last = sample, cursor
                        cursor = (cursor + 1) % DEPTH
            rows.append(dict(inputs=dict(pins, sample=sample, address=address, read_en=int(enable)),
                             expect=dict(result, observed=q, cursor=cursor)))
    require(counts["normal_writes"] == stats["delivered"] and counts["fill_writes"] == DEPTH,
            "one capture required per delivery")
    require(len(set(ram)) == DEPTH and None not in ram and sweep == DEPTH, "incomplete sweep")
    return rows, dict(counts, normal_events=len(base), events=len(rows), sweep=sweep)


def encode(rows, *, warmup=0):
    return "".join(json.dumps(row if i >= warmup else dict(inputs=row["inputs"]),
                              sort_keys=True) + "\n" for i, row in enumerate(rows))
