"""Independent heartbeat deadlines, measured in accepted ticks."""
from random import Random

from ..stage13.cases import Case

FIRST = (3, "alerts", 0, 1)
ERROR = {False: "E_RANGE", True: "E_RANGE"}


def stimuli():
    yield 1, 1, 511
    yield 0, 1, 2
    for _ in range(8):
        yield 0, 1, 0
    for pad in range(9):
        # Clear each alert with time paused, then hit every threshold.
        yield 0, 0, 1 << pad
        for _ in range(7):
            yield 0, 1, 0
    yield 1, 0, 0
    rng = Random(139)
    for i in range(512):
        yield int(i % 97 == 96), int(i % 5 != 1), rng.getrandbits(9) & rng.getrandbits(9)


def spec(edited):
    active = [(1, 2), (3, 5), (5, 3), (6, 7)] if edited else [(1, 2), (3, 5), (6, 3), (8, 4)]
    rows = []
    time = 0
    deadline = {}
    alerts = 0
    for rst, tick, beat in stimuli():
        before = dict(alerts=alerts)
        time += tick
        for pad, period in active:
            if rst or beat & (1 << pad):
                deadline[pad] = time + period
        alerts = sum(1 << bit for bit, (pad, _) in enumerate(active) if time >= deadline[pad])
        rows.append((dict(rst=rst, tick=tick, beat=beat), dict(alerts=alerts), before))
    sites = {f"watch$gen${pad}": f"timer$K${period}" for pad, period in active}
    case = Case("watchdog", {}, dict(clk=1, rst=1, tick=1, beat=9),
                dict(alerts=len(active)), rows, sum(period.bit_length() for _, period in active))
    return case, sites


def edits(plain):
    if plain:
        return ([("pin=6", "pin=5"), ("pin=7", "pin=6"), ("pin=8", "pin=7"),
                 ("[0,2,3,5]", "[0,2,3,4]")],
                [("$gather(BANKS.pin, SELECT)", "[6,8,1,3]")],
                [("[0,2,3,5]", "[0,2,3,6]")])
    return ([("START = 6", "START = 5"), ("ticks=7, on=0", "ticks=7, on=1"),
             ("ticks=4, on=1", "ticks=4, on=0")],
            [("$concat(A, B)", "$concat(B, A)")],
            [("ticks=6, on=0", "ticks=6, on=2")])
