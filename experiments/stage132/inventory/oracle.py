"""Independent inventory field model, not an Xumi implementation."""
from random import Random

DEPTHS = (5, 8)
FAULTS = ('read_old', 'write_all', 'no_hold', 'ignore_busy')


def pack(busy, aisle, offset):
    return busy * 512 + aisle * 64 + offset % 64


def stimuli(depth):
    def row(at, busy, aisle, offset, mask=1023, *, we=1, re=1, ra=None, rst=0):
        return dict(rst=rst, wa=at, we=we, change=pack(busy, aisle, offset),
                    mask=mask, re=re, ra=at if ra is None else ra)
    yield row(1, 1, 2, -1, rst=1)
    for i in range(depth):
        yield row(i, i % 2, (i + 2) % 8, i, re=0)
    yield row(1, 0, 0, 0, we=0)
    yield row(1, 0, 7, -32, 32)
    yield row(0, 1, 1, 3, re=0)
    yield row(1, 0, 0, 0, rst=1)
    yield row(1, 0, 0, 0, we=0)
    yield row(1, 0, 0, 0, 512)
    yield row(1, 1, 7, -1, 0)
    if depth < 8:
        yield row(7, 1, 7, -1)
    rng = Random(132_000 + depth)
    for _ in range(351):
        at = rng.randrange(8)
        yield row(at, rng.randrange(2), rng.randrange(8), rng.randrange(-32, 32),
                  rng.randrange(1024), we=rng.randrange(2), re=rng.randrange(2),
                  ra=rng.choice((at, rng.randrange(8))), rst=int(rng.randrange(19) == 0))
    for at in range(depth):
        yield row(at, 0, 0, 0, we=0)


def fields(value):
    busy, tail = divmod(value, 512)
    aisle, offset = divmod(tail, 64)
    return busy, aisle, offset


def vectors(depth, fault=None):
    positions = [(None, None, None)] * depth
    empty = (0, 0, 0)
    item = empty

    def output():
        busy, aisle, offset = item
        return dict(item=pack(*item), blocked=int((busy or fault == 'ignore_busy') and offset >= 32))

    for index, pins in enumerate(stimuli(depth)):
        vector = {'inputs': pins}
        if index:
            vector['before'] = output()
        if pins['rst']:
            item = empty
        else:
            addr, read = pins['wa'], pins['ra']
            prior = positions[read] if read < depth else empty
            if pins['we'] and addr < depth:
                mask = 1023 if fault == 'write_all' else pins['mask']
                updated = []
                for cur, new, keep in zip(positions[addr], fields(pins['change']), fields(mask)):
                    if cur is None and mask != 1023:
                        raise ValueError("partial initialization")
                    updated.append(((cur or 0) & ~keep) | (new & keep))
                positions[addr] = tuple(updated)
            if pins['re'] or fault == 'no_hold':
                item = positions[read] if read < depth and fault != 'read_old' else prior
        vector['expect'] = output()
        yield vector
