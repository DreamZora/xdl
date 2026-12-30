"""Dead-time by absolute sample number; brightness by integer addition."""
from random import Random


def pacing(gap, low):
    # After accepting at time t, ignore the next gap events, not just requests.
    earliest = 0
    previous = 0
    rng = Random(158)
    for t in range(129):
        reset = int(t % 31 == 0)
        request = (1 - int(low)) if t < 9 else rng.randrange(2)
        if reset:
            earliest = t + 1
        accepted = int(request == (not low) and t >= earliest)
        if accepted:
            earliest = t + gap + 1
        row = dict(inputs=dict(rst=reset, request=request), expect=dict(accepted=accepted))
        if t:
            row["before"] = dict(accepted=previous)
        yield row
        previous = accepted


def luminance(extra, negative):
    last = 0
    rng = Random(159)
    for t in range(129):
        group = [rng.randrange(256) for _ in range(4)]
        if t in (1, 2, 3):
            group = [[1, 7, 63, 129], [255]*4, [0]*4][t-1]
        inputs = dict(rst=int(t % 29 == 0), sample=int(t % 7 not in (4, 6)),
                      pixels=int.from_bytes(group, 'little'))
        row = dict(inputs=inputs)
        if t:
            row["before"] = dict(intensity=last)
        if inputs["rst"]:
            last = 0
        elif inputs["sample"]:
            selected = group[:1 + extra]
            last = sum(255 - pixel if negative else pixel for pixel in selected)
        yield dict(row, expect=dict(intensity=last))


def cases():
    for count in (0, 1, 3):
        for option in (False, True):
            yield ("pacer", count, option, dict(clk=1, rst=1, request=1), dict(accepted=1),
                   list(pacing(count, option)))
            yield ("box_sum", count, option, dict(clk=1, rst=1, sample=1, pixels=32),
                   dict(intensity=10), list(luminance(count, option)))
