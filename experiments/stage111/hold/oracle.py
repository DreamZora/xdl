"""Hidden deterministic challenges. Neither RTL nor simulator supplies expected bits."""
from random import Random

LOG = {"rst": 1, "pause": 1, "offer": 1, "sample": 8, "refresh": 1, "slot": 3}
MARK = {"rst": 1, "put": 1, "dst": 2, "tag": 5, "get": 1, "src": 2}


def traffic(log):
    if log:
        yield 1, 1, 1, 99, 1, 0
        yield 0, 0, 0, 52, 1, 7
        for slot in range(10):
            yield 0, 0, 1, slot + 1, 1, slot % 8
        yield 0, 1, 1, 255, 1, 0
    else:
        yield 1, 1, 0, 3, 1, 0
        for dst in range(4):
            yield 0, 1, dst, 7 * dst, 1, dst
            yield 0, 1, dst, dst + 1, 1, dst
        yield 1, 1, 2, 26, 1, 3
    rng = Random(195 if log else 297)
    for i in range(2077):
        pins = LOG if log else MARK
        values = (rng.randrange(1 << width) for k, width in pins.items() if k != "rst")
        yield int(i in (251, 1021, 1984)), *values
    if log:
        yield 0, 1, 1, 61, 1, 3
        yield 0, 0, 1, 193, 1, 7
        for slot in range(8):
            yield 0, 0, 0, 244, 1, slot
    else:
        yield 0, 1, 0, 31, 1, 0
        for src in range(4):
            yield 0, 0, 1, 0, 1, src


def vectors(log):
    data, cursor, outputs = {}, 0, None
    for pins in traffic(log):
        before = outputs
        if log:
            rst, pause, offer, value, read, src = pins
            write, dest = offer and not pause, cursor
            read = read and not pause
        else:
            rst, write, dest, value, read, src = pins
        if rst:
            data.clear()
            cursor = 0
        elif log and write:
            cursor = (cursor + 1) % 8
        hit = int(not rst and read and src in data)
        outputs = dict(hit=hit, value=data[src] if hit else 0)
        if log:
            outputs.update(cursor=cursor, committed=int(not rst and write))
        if write and not rst:
            data[dest] = value
        row = dict(inputs=dict(zip(LOG if log else MARK, pins, strict=True)), expect=outputs)
        if before is not None:
            row.update(before=before)
        yield row


FIRST_ERROR = 1025
