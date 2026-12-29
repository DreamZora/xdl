"""Public oracles: signed measurement failover and independent operation controls."""
from itertools import product


def samples(width):
    limit = 1 << width
    saved = 0

    def read():
        alarm, raw = divmod(saved, limit)
        value = raw if raw < limit // 2 else raw - limit
        return dict(reading=saved, alarm=alarm, negative=int(value < 0))

    reset = dict(rst=1, tick=1, primary=1, backup=3, prefer_backup=0)
    yield dict(inputs=reset, expect=read())
    for a, b, prefer in product(range(2 * limit), range(2 * limit), range(2)):
        before = read()
        # Prefer a working source. If both are in alarm, still record one.
        first, other = (b, a) if prefer else (a, b)
        saved = other if first >= limit and other < limit else first
        yield dict(inputs=dict(rst=0, tick=1, primary=a, backup=b, prefer_backup=prefer),
                   before=before, expect=read())
        yield dict(inputs=dict(rst=0, tick=0, primary=b, backup=a, prefer_backup=prefer),
                   before=read(), expect=read())
    before = read()
    saved = 0
    yield dict(inputs=reset, before=before, expect=read())


def commands():
    # Both command lanes include reserved code 3; reset overrides all enables.
    dest, left, right = 0, 0, 0

    def read():
        return dict(dest=dest, left=left, right=right, fire=int(left == 2),
                    invalid=int(3 in (left, right)))

    reset = dict(rst=1, enables=7, swap=0, port_a=1, port_b=2, cmd_a=2, cmd_b=3)
    yield dict(inputs=reset, expect=read())
    for a, b, x, y, mask, swap in product(*([range(4)] * 4), range(8), range(2)):
        before = read()
        if mask & 4:
            dest = (a, b)[swap]
        if mask & 2:
            left = (x, y)[swap]
        if mask & 1:
            right = (x, y)[1 - swap]
        yield dict(inputs=dict(rst=0, enables=mask, swap=swap, port_a=a, port_b=b, cmd_a=x, cmd_b=y),
                   before=before, expect=read())
    before = read()
    dest, left, right = 0, 0, 0
    yield dict(inputs=reset, before=before, expect=read())


def cases():
    for width in (3, 4):
        yield ("sample_log", width,
               dict(clk=1, rst=1, tick=1, primary=width+1, backup=width+1, prefer_backup=1),
               dict(reading=width+1, negative=1, alarm=1), list(samples(width)))
    yield ("command_bank", 0,
           dict(clk=1, rst=1, swap=1, enables=3, port_a=2, port_b=2, cmd_a=2, cmd_b=2),
           dict(dest=2, left=2, right=2, fire=1, invalid=1), list(commands()))
