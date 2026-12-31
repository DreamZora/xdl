"""Two independent scenarios: rain gauges and ticket issue counters."""
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
GAUGE = (HERE / "rain/gauge.xum").read_text()
DELAYED = GAUGE.replace(
    "        next latest", "        reg previous: uint[W] = 0\n        next latest"
).replace(
    "drive mark = latest", "next previous = take ? latest : previous\n        drive mark = previous"
)
BROKEN = DELAYED.replace("W <= 7", "W <= 6")
CHANGES = {
    "open": GAUGE,
    "mark": DELAYED,
    "reject": BROKEN,
    "moved": "// 雨量 🌧\n\n" + BROKEN,
    "fix": DELAYED,
    "undo": GAUGE,
    "repeat": GAUGE,
}
AFFECTED = {"rain.harbor.probe": 7, "rain.north.probe": 4, "rain.south.probe": 4}
DIRTY = ["gauge$W$4", "gauge$W$7", "rain", "reach$W$4", "reach$W$7"]
CLEAN = ["watch"]
INPUTS = dict(rst=1, tick=1, wet_a=1, wet_b=1, wet_c=1, a=4, b=4, c=7)
OUTPUTS = dict(hill=4, park=4, quay=7, age=3)


def rain(delayed):
    # nth latest accepted reading, or zero if there have not been n readings.
    lag = 2 if delayed else 1
    previous = None
    for i in range(257):
        rst, tick = int(i in (0, 96, 127, 255)), (i // 2) % 2
        wet = [(i >> n) % 2 for n in range(3)]
        data = ((5*i + 1) % 16, (9*i + 7) % 16, (37*i + 63) % 128)
        if rst:
            histories = [[0, 0] for _ in wet]
            ticks = 0
        else:
            ticks += tick
            for history, take, value in zip(histories, wet, data):
                if take:
                    history.append(value)
        measurements = [h[-lag] for h in histories]
        actual = dict(zip(OUTPUTS, (*measurements, ticks % 8)))
        row = dict(inputs=dict(zip(INPUTS, (rst, tick, *wet, *data))), expect=actual)
        if previous is not None:
            row["before"] = previous
        yield row
        previous = actual


GARAGE_INPUTS = dict(rst=1, permit=1, left=1, right=1, staff=1)


def ports(w):
    return dict(public_a=w, public_b=w, reserved=w + 1)


def garage(w, variant):
    """Only the east gate requires a permit; count entries at the arrival edge."""
    previous = None
    stimuli = [(1, 1, 1, 1, 1)]
    stimuli.extend((0, *bits) for bits in product(range(2), repeat=4))
    stimuli.extend([(0, 1, 0, 1, 1)] * (2 ** (w + 1) + 2))
    stimuli.extend([(1, 0, 1, 1, 1), (0, 0, 1, 1, 1), (0, 0, 0, 0, 0)])
    for vector in stimuli:
        rst, permit, left, right, staff = vector
        if rst:
            counts = [0, 0, 0]
            pending = (0, 0, 0)
        else:
            grants = (left, permit and right, staff)
            if variant == "original":
                grants = (left, right, staff)
            elif variant == "draft":
                grants, pending = pending, (permit * left, permit * right, permit * staff)
            for i, accepted in enumerate(grants):
                counts[i] += accepted
        current = {name: count % (1 << width)
                   for (name, width), count in zip(ports(w).items(), counts)}
        row = dict(inputs=dict(zip(GARAGE_INPUTS, vector)), expect=current)
        if previous is not None:
            row["before"] = previous
        yield row
        previous = current
