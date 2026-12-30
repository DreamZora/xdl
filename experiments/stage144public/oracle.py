"""State and field oracles: one queue per row or a physical fan-out by source."""
from collections import deque
from random import Random

from experiments.stage78lang import word


def window(r, c, w):
    pixels = [deque(['x' * (w + 1)] * c, maxlen=c) for _ in range(r)]
    rng = Random(144)
    for t in range(113):
        # Fill a cold window before asserting the first synchronous reset.
        data = [rng.getrandbits(w + 1) for _ in range(r)]
        pins = dict(rst=int(t in (8, 37, 91)), take=int(t % 7 not in (3, 4)),
                    column=sum(p << (i * (w + 1)) for i, p in enumerate(data)))
        for clk in (0, 1):
            if clk and pins['rst']:
                for line in pixels:
                    line.extend(['0' * (w + 1)] * c)
            elif clk and pins['take']:
                for line, new in zip(pixels, data, strict=True):
                    line.append(word(new, w + 1))
            tile = ''.join(word for line in reversed(pixels) for word in reversed(line))
            first = pixels[0][0]
            yield dict(pins, clk=clk), dict(tile=tile, lit=first[0], oldest=first[1:])


def switchboard(n, w):
    # Destinations per source. The fifth recorder taps the same item as the
    # fourth but the two have independent authorizations. Source 2 stays private.
    receivers = ((1,), (3, 4), (), (0,), (2,), (5,))
    field = w + 4
    state = ['x' * field] * 6
    for t in range(133):
        permits = (t + 1) % (1 << n)
        events = [((i + t) % 2, (t * 3 + i * 7) % (1 << w), i) for i in range(6)]
        bus = [str(alarm) + word(offset, w) + word(channel, 3)
               for alarm, offset, channel in events]
        pins = dict(rst=int(t in (4, 34, 96)), capture=int(t > 0 and t % 5 != 3),
                    incoming=int(''.join(reversed(bus)), 2), permit=permits)
        for clk in (0, 1):
            if clk and pins['rst']:
                state = ['0' * field] * 6
            elif clk and pins['capture']:
                state = bus
            visible = ['0' * field] * n
            for value, destinations in zip(state, receivers, strict=True):
                for dest in destinations:
                    if permits & (1 << dest):
                        visible[dest] = value
            yield dict(pins, clk=clk), dict(view=''.join(reversed(visible)),
                                           critical=visible[0][0], correction=visible[0][1:-3])


def cases():
    for r, c, w in [(1, 1, 1), (2, 3, 3), (3, 5, 9)]:
        yield ('window', dict(R=r, C=c, W=w),
               dict(clk=1, rst=1, take=1, column=r * (w + 1)),
               dict(tile=r * c * (w + 1), lit=1, oldest=w), list(window(r, c, w)))
    for n, w in [(1, 1), (5, 4), (6, 19)]:
        yield ('switchboard', dict(N=n, W=w),
               dict(clk=1, rst=1, capture=1, incoming=6 * (w + 4), permit=n),
               dict(view=n * (w + 4), critical=1, correction=w), list(switchboard(n, w)))
