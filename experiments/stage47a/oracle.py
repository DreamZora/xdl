"""Independent neighborhood sets and token histories for the two callers."""
from collections import Counter, deque
from random import Random

from ..stage39c import Design, require


CONFIGS = {
    "Morph": [dict(ROWS=2, COLS=3, DILATE=0), dict(ROWS=3, COLS=4, DILATE=1),
              dict(ROWS=1, COLS=1, DILATE=0)],
    "Deskew": [dict(LANES=2, W=5, DELAY=2, SKEW=1), dict(LANES=3, W=7, DELAY=3, SKEW=0),
               dict(LANES=1, W=1, DELAY=1, SKEW=0)],
}


def image(ROWS, COLS, DILATE):
    width = ROWS*COLS
    inputs = dict(rst=1, take=1, pixels=width)
    d = Design("Morph", "", inputs, dict(frame=width), "pixels", "frame")
    return d, width


def align(LANES, W, DELAY, SKEW):
    inputs = dict(rst=1, advance=LANES, valid=LANES, words=LANES*W)
    d = Design("Deskew", "XDelay", inputs, dict(packets=LANES*(W+1)), "words", "packets")
    return d, (W+1)*sum(DELAY+i*SKEW for i in range(LANES))


def frames(counts, ROWS, COLS, DILATE):
    mask = (1 << (ROWS*COLS))-1
    reset = dict(rst=1, pixels=mask, take=1)
    yield reset, dict(frame=0)
    current = 0
    for word in range(mask+1):
        # One transaction per entire frame, with a complementary frame while paused.
        if word % 7 == 0:
            counts["paused"] += 1
            yield dict(pixels=mask ^ word, rst=0, take=0), dict(frame=current)
        active = {divmod(i, COLS) for i in range(ROWS*COLS) if word & (1 << i)}
        current = 0
        for row in range(ROWS):
            for col in range(COLS):
                region = {(max(0, row-dr), max(0, col-dc)) for dr in (0, 1) for dc in (0, 1)}
                lit = bool(region & active) if DILATE else region <= active
                current += int(lit) << (row*COLS+col)
        counts["accepted"] += 1
        yield dict(pixels=word, rst=0, take=1), dict(frame=current)
    yield reset, dict(frame=0)


def tokens(counts, LANES, W, DELAY, SKEW):
    depths = [DELAY + (i if SKEW else 0) for i in range(LANES)]
    queues = [deque([None]*size, maxlen=size) for size in depths]
    rng = Random(470)
    mask = (1 << LANES)-1
    for tick in range(384):
        pins = dict(rst=int(tick in (0, 49, 159)), advance=rng.randrange(mask+1),
                    valid=rng.randrange(mask+1), words=rng.getrandbits(W*LANES))
        if tick < 5:
            pins.update(advance=mask, valid=mask, words=227 & ((1 << (W*LANES))-1))
        if tick >= 376:
            pins.update(advance=mask, valid=0)
        output = 0
        for lane, q in enumerate(queues):
            if pins["rst"]:
                counts["flushed"] += sum(x is not None for x in q)
                q.extend([None]*q.maxlen)
            elif pins["advance"] & (1 << lane):
                counts["delivered"] += int(q[0] is not None)
                incoming = None
                if pins["valid"] & (1 << lane):
                    counts["accepted"] += 1
                    incoming = (pins["words"] >> (lane*W)) % (1 << W)
                q.append(incoming)
            elif q[0] is not None:
                counts["held"] += 1
            if q[0] is not None:
                output |= ((1 << W) + q[0]) << ((W+1)*lane)
        yield pins, dict(packets=output)
    require(counts["held"] and counts["flushed"] and
            counts["delivered"]+counts["flushed"] == counts["accepted"], counts)


def trace(top, params):
    design, schedule = {"Morph": (image, frames), "Deskew": (align, tokens)}[top]
    d, state = design(**params)
    rows, counts = [], Counter()
    for pins, result in schedule(counts, **params):
        row = dict(inputs=pins, expect=result)
        if rows:
            row["before"] = rows[-1]["expect"]
        rows.append(row)
    return d, rows, counts, state
