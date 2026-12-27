"""Independent transition tests and transaction histories for both callers."""

from itertools import product
from random import Random

from ..stage13.cases import Case


def width(n):
    return max(1, n.bit_length())


def probe(name, params, inputs, outputs, bits, scenarios):
    """Start each short trajectory from a known state."""
    rows = []
    zero = {k: int(k == "empty") for k in outputs}
    prior = zero
    for trajectory in scenarios:
        pins = {k: 0 for k in inputs}
        before = prior.copy()
        if name == "XModulo":
            before["wrap"] = 0
        rows.append((dict(rst=1, **pins), zero, before))
        prior = zero
        for values, expected in trajectory:
            pins = dict(zip(inputs, values, strict=True))
            after = dict(zip(outputs, expected, strict=True))
            before = prior.copy()
            if name == "XModulo":
                before["wrap"] = int(pins["enable"] and not pins["clear"]
                                     and before["index"] == params["N"] - 1)
            rows.append((dict(rst=0, **pins), after, before))
            prior = after
    return Case(name, params, dict(clk=1, rst=1, **inputs), outputs, rows, bits)


def modulo(n):
    def cases():
        for position, en, clear in product(range(n), range(2), range(2)):
            values = [(1, 0)] * position + [(en, clear)]
            transfers = 0
            trajectory = []
            for enable, reset in values:
                transfers = 0 if reset else transfers + enable
                index = transfers % n
                tick = int(enable and not reset and (index+1) % n == 0)
                trajectory.append(((enable, reset), (index, tick)))
            yield trajectory

    w = width(n-1)
    return probe("XModulo", dict(N=n), dict(enable=1, clear=1), dict(index=w, wrap=1), w, cases())


def bounded(limit):
    def cases():
        for count, clear, up, down in product(range(limit+1), range(2), range(2), range(2)):
            value = 0
            trajectory = []
            for c, inc, dec in [(0, 1, 0)] * count + [(clear, up, down)]:
                value = 0 if c else max(0, min(limit, value + inc - dec))
                trajectory.append(((c, inc, dec), (value, int(value == 0), int(value == limit))))
            yield trajectory

    w = width(limit)
    return probe("XBoundedCounter", dict(LIMIT=limit), dict(clear=1, up=1, down=1),
                 dict(value=w, empty=1, full=1), w, cases())


def edges():
    def cases():
        for sequence in product(list(product(range(2), repeat=2)), repeat=3):
            accepted = [0]
            trajectory = []
            for enable, level in sequence:
                change = 0
                if enable:
                    accepted.append(level)
                    change = accepted[-1] - accepted[-2]
                trajectory.append(((enable, level), (int(change > 0), int(change < 0))))
            yield trajectory

    return probe("XEdges", {}, dict(enable=1, level=1), dict(rise=1, fall=1), 3, cases())


def pulse(length):
    def cases():
        for gap, trigger, cancel in product(range(length+1), range(2), range(2)):
            values = [(1, 0)] + [(0, 0)] * gap + [(trigger, cancel)] + [(0, 0)] * length
            until = 0
            trajectory = []
            for step, (start, stop) in enumerate(values):
                if stop:
                    until = step
                elif start:
                    until = step + length
                trajectory.append(((start, stop), (int(step < until),)))
            yield trajectory

    return probe("XPulseStretch", dict(LENGTH=length), dict(trigger=1, cancel=1),
                 dict(active=1), width(length), cases())


def sticky(w):
    def cases():
        rng = Random(4603)
        trials = (product(range(1 << w), repeat=3) if w < 8 else
                  (tuple(rng.getrandbits(w) for _ in range(3)) for _ in range(256)))
        for previous, events, ack in trials:
            result = sum(1 << i for i in range(w) if events & (1 << i)
                         or previous & (1 << i) and not ack & (1 << i))
            yield [((previous, 0), (previous,)), ((events, ack), (result,))]

    return probe("XStickyBits", dict(W=w), dict(set_bits=w, clear_bits=w),
                 dict(pending=w), w, cases())


def traffic(n, limit, length):
    # rst, run/offer, level/ready, restart/abort, drain/consume, ack, cancel
    idle = (0,) * 7
    high = (0, 1, 1, 0, 0, 0, 0)
    low = (0, 1, 0, 0, 0, 0, 0)
    reset = (1, 1, 1, 0, 1, 3, 1)
    yield reset
    yield from [high] * (n - 1) + [idle, high, (0, 0, 0, 0, 1, 3, 1)]
    yield from ([low] * n + [high] * n) * (limit + 2)
    yield from [high] * (n-1) + [(0, 1, 1, 1, 1, 3, 0)]
    yield from [(0, 0, 0, 0, 1, 3, 0)] * (limit + 2)
    yield from [high] * (n-1) + [reset]
    rng = Random(4604)
    for i in range(256):
        yield (int(i in (63, 217)), rng.randrange(2), rng.randrange(2),
               int(rng.randrange(19) == 0), rng.randrange(2), rng.randrange(4), rng.randrange(2))
    yield from [idle] * (length + 2)


def project(name, n, limit, length):
    meter = name == "SampleMeter"
    inputs = dict(run=1, level=1, restart=1, drain=1) if meter else dict(
        offer=1, ready=1, abort=1, consume=1)
    names = (("phase", "tick", "rise", "fall", "lamp", "backlog") if meter
             else ("addr", "commit", "stall_start", "stall_end", "lamp", "groups"))
    outputs = dict(zip(names, (width(n-1), 1, 1, 1, 1, width(limit)), strict=True))
    outputs.update(empty=1, full=1, flags=2)
    inputs = dict(rst=1, **inputs, ack=2, cancel=1)
    rows = []
    transfers = change = count = flags = until = 0
    readings = [0]
    for step, request in enumerate(traffic(n, limit, length)):
        rst, en, level, clear, remove, ack, cancel = request
        take = en and (meter or level) and not clear

        def view(now):
            last = int(take and (transfers+1) % n == 0)
            values = (transfers % n, last, int(change > 0), int(change < 0), int(now < until),
                      count, int(count == 0), int(count == limit), flags)
            return dict(zip(outputs, values, strict=True))

        before = view(max(step-1, 0))
        if rst:
            transfers = change = count = flags = until = 0
            readings = [0]
        else:
            transfers = 0 if clear else transfers + int(take)
            end = int(take and transfers % n == 0)
            event = int(change > 0) if meter else end
            set_flags = event + 2 * (int(change < 0) if meter else int(change > 0))
            flags = set_flags | (flags & ~ack)
            if cancel:
                until = step
            elif event:
                until = step + length
            count = 0 if meter and clear else max(0, min(limit, count + event - remove))
            change = 0
            if not meter or end:
                readings.append(level if meter else int(en and not level and not clear))
                change = readings[-1] - readings[-2]
        rows.append((dict(zip(inputs, request, strict=True)), view(step), before))
    bits = width(n-1) + width(limit) + width(length) + 5
    return Case(name, dict(N=n, LIMIT=limit, LENGTH=length), dict(clk=1, **inputs), outputs, rows, bits)


DEFAULTS = {"SampleMeter": (3, 4, 7), "BurstMonitor": (4, 3, 5)}


def plans():
    for spec, values in ((modulo, (1, 3, 8, 17)), (bounded, (1, 5, 16)),
                         (pulse, (1, 3, 8)), (sticky, (1, 3, 8))):
        yield from map(spec, values)
    yield edges()
    for name, default in DEFAULTS.items():
        for params in ((1, 1, 1), default, (17, 8, 16)):
            yield project(name, *params)
