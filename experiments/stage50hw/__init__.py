"""F34 input and expectation models, independent of candidate hardware."""
from itertools import product
from random import Random

from ..baselines import fir
from ..stage13.cases import Case
from ..stage46h import products


def nested():
    def signed(x, w):
        high = 1 << (w - 1)
        return (x ^ high) - high

    rows = []
    for a, b, c, flag in product(range(8), range(16), range(4), range(2)):
        s, u = signed(a, 3) * signed(b, 4), a * b
        adj = signed((a + 3) % 8, 3) * signed((b - 1) % 16, 4) + 9
        rows.append((dict(a=a, b=b, c=c, flag=flag),
                     dict(joined=(s % 128) * 128 + u, negative=int(s < 0),
                          chain=(s * signed(c, 2)) % 512, middle=(u // 8) % 8,
                          order=int(s % 128 < u), chosen=s % 128 if flag else u,
                          adjusted=adj % 128)))
    return Case("Nested", {}, dict(a=3, b=4, c=2, flag=1),
                dict(joined=14, negative=1, chain=9, middle=3, order=1, chosen=7, adjusted=7), rows)


def address():
    """Sample a held request only on acceptance. Derive responses from a transaction queue."""
    rng = Random(500213)
    inputs = dict(rst=1, valid_in=1, ready_out=1, tag=5, base=19, row=7, pitch=11, offset=11)
    outputs = dict(ready_in=1, valid_out=1, tag_out=5, address=20)
    rows = []
    requests = [(31, 524287, 127, 2047, 2047), (0, 0, 0, 0, 0), (2, 17, 3, 1000, 2)]
    requests += [tuple(rng.getrandbits(w) for w in (5, 19, 7, 11, 11)) for _ in range(1024)]
    index = 0
    queue = []
    pending = None
    events = dict(delivered=0, cancelled=0, stalled=0, replaced=0)

    def observe():
        tag, address = queue[0] if queue else (0, 0)
        return dict(ready_in=int(not queue or ready), valid_out=int(bool(queue)),
                    tag_out=tag, address=address)

    while index < len(requests) or queue:
        i = len(rows)
        reset = int(i in (0, 4, 32, 78, 813, 947))
        ready = int((i >= 5 and rng.randrange(3) > 0) or i == 1)
        if pending is None and index < len(requests) and (i < 10 or rng.randrange(4)):
            pending = requests[index]
        tag, base, row, pitch, offset = pending or (9, 12, 119, 42, 513)
        pins = dict(rst=reset, valid_in=int(pending is not None), ready_out=ready,
                    tag=tag, base=base, row=row, pitch=pitch, offset=offset)
        before = observe()
        if reset:
            events["cancelled"] += len(queue)
            queue.clear()
        else:
            events["stalled"] += int(bool(queue) and not ready)
            if queue and ready:
                events["delivered"] += 1
                events["replaced"] += int(pending is not None)
                queue.pop()
            if pending and not queue:
                queue.append((tag, base + row * pitch + offset))
                index += 1
                pending = None
        rows.append((pins, observe(), before))
    return Case("BlockAddress", {}, dict(clk=1, **inputs), outputs, rows, 26), events


def apps():
    rows, _ = fir.suite()
    yield Case("Fir5", {}, dict(clk=1, **fir.INPUTS), fir.OUTPUTS, rows, 52)
    yield address()[0]


def cases():
    yield from apps()
    yield nested()
    for a, b in [(65, 65), (64, 64), (1, 65), (65, 1), (1, 66), (66, 1),
                 (32, 32), (17, 17), (8, 17), (17, 8), (8, 8), (9, 120)]:
        yield products(a, b)
    for a, b in product(range(1, 6), repeat=2):
        yield products(a, b)
