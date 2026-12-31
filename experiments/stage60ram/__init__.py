"""Independent per-bit RAM history and explicit level events for the HX1K replay."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path

from ..stage36a.oracle import require, samples

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PACKAGE = ROOT / "extensions/ice40/ram"
MODEL = "b5b2bcd86c0d6eea269015aaebff1d5fb66e7ec3f7eded0bde07406e5ac99527"
CELLS = dict(SB_DFF=24, SB_DFFE=32, SB_DFFESR=33, SB_DFFSR=32, SB_LUT4=120, SB_RAM40_4K=1)
LINKS = [["clk", "cells.0.0.RCLK"], ["clk", "cells.0.0.WCLK"], ["re", "cells.0.0.RCLKE"]]
LINKS.extend([f"raddr[{i}]", f"cells.0.0.RADDR[{i}]"] for i in range(8))


def cycles():
    # The manual Xumi forwards enabled lanes to make the collision read return
    # post-write data. The independent array applies one bit update at a time.
    delayed = None
    for name, pins, old, q in samples(new=True):
        before = dict(q=old, delayed=delayed) if old is not None else None
        delayed = 0 if pins["rst"] else old
        after = dict(q=q, delayed=delayed)
        yield name, pins, before, after
        if name == "walk":
            # Unmask the state of the physical RAM by removing forwarding.
            delayed = q
            yield "observe", dict(pins, we=0, wdata=0, mask=0), after, dict(q=q, delayed=q)


def events():
    for _, pins, before, after in cycles():
        row = dict(inputs=dict(clk=0, **pins))
        if before is not None:
            row["expect"] = before
        yield row
        for clk in (1, 0):
            yield dict(inputs=dict(clk=clk, **pins), expect=after)


def inputs(work):
    counts = Counter()
    with (work / "stimulus.txt").open("w") as stim:
        for name, pins, _, _ in cycles():
            counts[name] += 1
            print(*(f"{value:x}" for value in pins.values()), file=stim)
    with (work / "events.jsonl").open("w") as stream:
        for row in events():
            print(json.dumps(row, separators=(",", ":")), file=stream)
    plan = dict(format="xumi-replay-v1", top="Ram", events=3*counts.total(), warmup=1,
                inputs=dict(clk=1, rst=1, re=1, raddr=8, we=1, waddr=8, wdata=16, mask=16),
                outputs=dict(q=16, delayed=16), clocks=dict(clk="rising"), cells=CELLS, links=LINKS,
                model=dict(files={"cells_sim.v": MODEL}, sources=["cells_sim.v"],
                           defines=["NO_ICE40_DEFAULT_ASSIGNMENTS"]))
    (work / "contract.json").write_text(json.dumps(plan, indent=2) + "\n")
    return dict(counts=counts, cycles=counts.total(), events=plan["events"])


def altered(netlist, pin):
    """Only exchange two independent live positions in the real RAM pin vector."""
    require(pin in ("MASK", "WADDR", "RADDR"), pin)
    changed = deepcopy(netlist)
    ram = changed["modules"]["Ram"]["cells"]["cells.0.0"]
    wires = ram["connections"][pin]
    require(ram["type"] == "SB_RAM40_4K" and all(type(i) is int for i in wires[:2])
            and wires[0] != wires[1], f"unexpected {pin} wires")
    wires[0], wires[1] = wires[1], wires[0]
    return changed
