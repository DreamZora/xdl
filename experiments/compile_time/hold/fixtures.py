"""Reference values from physical positions and pulse timestamps."""

from itertools import product

from experiments.constant_math.hold.fixtures import Case, clock


def travel(length, pitch, mode):
    marks = list(range(0, length, pitch))
    if mode == 2 and marks[-1] != length-1:
        marks.append(length-1)
    return marks


def plot(x, y, pitch, mode):
    horizontal = travel(x, pitch, mode)
    vertical = travel(y, pitch, mode)
    xw = max(1, (len(horizontal)-1).bit_length())
    yw = max(1, (len(vertical)-1).bit_length())
    turns = {position: index % 2 for index, position in enumerate(vertical)}
    rows = []
    for col, row in product(range(1 << xw), range(1 << yw)):
        if row == 0:
            clock(rows, dict(rst=1, col=col, row=1), dict(stamp=0))
        valid = col < len(horizontal) and row < len(vertical)
        reverse = turns[vertical[row]] if valid else 0
        fields = f"{int(valid)}{reverse}{row:0{yw}b}{col:0{xw}b}"
        clock(rows, dict(rst=0, col=col, row=row), dict(stamp=int(fields, 2)))
    width = 2 + yw + xw
    return Case("plot", dict(X=x, Y=y, PITCH=pitch, MODE=mode), {},
                dict(rst=1, col=xw, row=yw), dict(stamp=width), dict(held=width), rows)


def pulse(on, period, hz):
    # Count tick starts in the half-open period, including a final partial tick.
    total = 0
    while total * 1000 < period * hz:
        total += 1
    width = total.bit_length()
    rows = []
    for tick in range(1 << width):
        high = tick * 1000 < on * hz
        done = tick * 1000 >= period * hz
        word = (high << (width+1)) | (done << width) | tick
        clock(rows, dict(rst=1, tick=tick), dict(stamp=0))
        clock(rows, dict(rst=0, tick=tick), dict(stamp=word))
    return Case("pulse", dict(ON_MS=on, PERIOD_MS=period, HZ=hz), {},
                dict(rst=1, tick=width), dict(stamp=width+2), dict(held=width+2), rows)


PLOT = [plot(*params) for params in (
    (14, 16, 3, 2), (14, 16, 3, 1), (1, 1, 5, 2), (5, 1, 8, 1),
    (1, 6, 8, 2), (9, 4, 1, 1), (16, 5, 5, 2), (33, 9, 4, 1))]
PULSE = [pulse(*params) for params in (
    (3, 10, 1200), (2, 10, 1200), (1, 1, 1), (1, 8, 1000),
    (7, 8, 999), (13, 13, 1001), (4, 6, 250), (17, 31, 2000))]
