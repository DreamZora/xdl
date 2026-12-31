"""Independent threshold oracle and expected two-document snapshots."""
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
WINDOW = HERE / "window"
TOP, LEAF = "watch.xum", "limit.xum"
ORIGINAL = {name: (WINDOW / name).read_text() for name in (TOP, LEAF)}
ROUNDS = 101
CYCLE = ("stale_port", "three", "two")


def oracle(lanes):
    limit = 8 ** lanes
    reset = dict(rst=1, valid=1, samples=limit - 1)
    stimuli = [reset]
    stimuli.extend(dict(rst=0, valid=v, samples=s) for v, s in product((0, 1), range(limit)))
    stimuli.extend([reset, dict(rst=0, valid=1, samples=5 * 8 ** (lanes - 1))])
    previous = None
    for inputs in stimuli:
        largest = max((inputs["samples"] // 8 ** i) % 8 for i in range(lanes))
        trip = int(not inputs["rst"] and inputs["valid"] and largest >= 5)
        row = dict(inputs=inputs, expect=dict(trip=trip))
        if previous is not None:
            row.update(before=previous)
        yield row
        previous = row["expect"]


def expected(lanes):
    trace = [dict(sample=i, before=row.get("before"), after=row["expect"])
             for i, row in enumerate(oracle(lanes), 1)]
    return trace + [dict(samples=len(trace), checked=len(trace), status="ok", engine="interpreter")]
