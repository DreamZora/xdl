"""Independent input sets and expected rising-edge histories."""
from itertools import product
from random import Random


DELAY_SIZES = [(5, 3), (1, 2), (13, 4), (33, 1)]
PEAK_SIZES = [6, 1, 2, 11]
PIN_FAULTS = {
    "parameter": ("T", "U"),  # rename T throughout
    "direction": ("input wire [T-1:0] tag", "output wire [T-1:0] tag"),
    "width": ("input wire [T-1:0] tag", "input wire [T:0] tag"),
    "sign": ("signed [W-1:0] sample", "[W-1:0] sample"),
}
TIMING_FAULTS = {
    "latency": ("assign {valid, reading, label} = last;",
                "assign valid = last[W+T]; assign label = last[T-1:0]; "
                "assign reading = first[W+T-1:T];"),
    "reset": ("if (rst)", "if (rst && advance)"),
    "drop": ("take && !drop", "take"),
}


def delay(w, t):
    """Only the two most recent advances since reset affect the outputs."""
    top, mask, tags = 1 << (w - 1), (1 << w) - 1, (1 << t) - 1
    # reset, advance, take, drop, sample, tag
    rows = [
        (1, 1, 1, 0, 1, 1),
        (0, 1, 1, 0, top, tags),
        (0, 0, 1, 0, 0, 0),
        (0, 1, 1, 0, mask, 1),
        (0, 0, 1, 1, 0, 0),
        (1, 0, 0, 0, 0, 0),
        (0, 1, 1, 1, mask, 1),
        (0, 1, 1, 0, 1, tags),
        (0, 1, 0, 0, top, 0),
        (0, 0, 0, 1, mask, 1),
        (0, 0, 1, 0, top, tags),
        (1, 1, 1, 0, 1, 1),
        (0, 1, 1, 0, 0, tags),
        (0, 1, 0, 1, mask, 1),
    ]
    rng = Random(120)
    for _ in range(96):
        rows.append((int(rng.randrange(13) == 0), rng.getrandbits(1),
                     rng.getrandbits(1), rng.getrandbits(1),
                     rng.getrandbits(w), rng.getrandbits(t)))
    history = []
    for rst, advance, take, drop, sample, tag in rows:
        if rst:
            history.clear()
        elif advance:
            history.append((sample, tag) if (take, drop) == (1, 0) else None)
        word = history[-2] if len(history) >= 2 else None
        yield (dict(rst=rst, advance=advance, take=take, drop=drop, sample=sample, tag=tag),
               dict(valid=int(word is not None), reading=word[0] if word else 0,
                    label=word[1] if word else 0))


def peak(w):
    """Segment maxima; a new segment is opened by an accepted restart."""
    mask = (1 << w) - 1
    values = sorted({0, 1, mask // 2, mask - 1, mask})
    rows = [(1, 1, 1, mask)]
    for base, sample, put, restart in product(values, values, range(2), range(2)):
        rows.extend([(0, 1, 1, base), (0, put, restart, sample),
                     (0, 0, 1, mask), (1, put, restart, sample)])
    segment = [0]
    for rst, put, restart, sample in rows:
        old = max(segment)
        if rst or (put and restart):
            segment.clear()
        segment.append(sample if put and not rst else 0)
        level = max(segment)
        yield (dict(rst=rst, put=put, restart=restart, sample=sample),
               dict(level=level, changed=int(not rst and level != old)))
