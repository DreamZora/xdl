"""Pin-only models. A one-entry queue and mutually exclusive sets of driven lines."""
import random

CASES = {
    "Peak": ((1, 1), (2, 3), (3, 5), (7, 8)),
    "Interlock": ((1,), (3,), (5,), (17,), (63,)),
}
# One-based sample number, phase, observed pin. Header order is independent of XDL.
FAULTS = {
    "Peak": dict(equal=(2, "after", "dst_report"), tag=(2, "after", "dst_report"),
                 stall=(3, "after", "dst_report"), flush=(5, "before", "dst_valid")),
    "Interlock": dict(gap=(3, "before", "cmd_ready"), trip=(5, "after", "lines"),
                      reverse=(2, "after", "lines"), blocked=(5, "after", "running")),
}


def peak(n, w):
    limit = 2**w-1
    rng = random.Random(15200+100*n+w)
    pending = []

    def tick(values=None, threshold=0, tag=0, take=1, clear=0, reset=0):
        def pins():
            word, low = pending[0] if pending and not clear else (0, 0)
            return dict(src_ready=int(not clear and (take or not pending)),
                        dst_valid=int(not clear and bool(pending)), dst_report=word, dst_bypass=low)
        before = pins()
        live = values is not None
        bus = sum(value*2**(w*i) for i, value in enumerate(values or []))
        inputs = dict(rst=reset, flush=clear, src_valid=int(live), src_values=bus,
                      src_limit=threshold, src_tag=tag, dst_ready=take)
        if reset or clear:
            pending.clear()
        else:
            if take and pending:
                pending.pop()
            if live and not pending:
                high = max(values)
                safe = high <= threshold
                pending.append((((0 if safe else 8)+tag)*2**w + high, int(safe)))
        return dict(inputs=inputs, before=before, expect=pins())

    initial = tick(reset=1)
    del initial["before"]
    yield initial
    yield tick([limit]*n, limit, 2)
    yield tick([0]*n, 0, 5, take=0)
    yield tick([0]*n, 0, 5)
    yield tick([limit]*n, 0, 7, clear=1)
    yield tick([limit]*n, 0, 6)
    yield tick(reset=1)
    for i in range(n):
        for more in range(2):
            values = [limit if j == i else 0 for j in range(n)]
            yield tick(values, limit-more, i)
    if n*w <= 6:
        for bus in range(2**(n*w)):
            values = [bus//2**(i*w) % 2**w for i in range(n)]
            for bound in range(limit+1):
                yield tick(values, bound, bus % 8)
    offer = None
    for _ in range(512):
        if offer is None and rng.randrange(5):
            offer = ([rng.randrange(limit+1) for _ in range(n)], rng.randrange(limit+1), rng.randrange(8))
        row = tick(*(offer or ()), take=rng.randrange(2), clear=int(rng.randrange(19)==0),
                   reset=int(rng.randrange(47)==0))
        yield row
        if row["before"]["src_ready"] or row["inputs"]["flush"] or row["inputs"]["rst"]:
            offer = None
    if offer:
        yield tick(*offer)
    yield tick()
    yield tick()
    assert not pending


def interlock(w):
    maximum = 2**w-1
    rng = random.Random(25200+w)
    direction, opened = 0, set()

    def tick(mask=0, neg=0, inhibit=0, trip=0, valid=1, reset=0):
        nonlocal opened, direction
        request = -1 if neg else 1

        def pins():
            bank = w if direction == 1 else 0
            return dict(cmd_ready=int(not valid or request*direction != -1),
                        lines=sum(2**(i+bank) for i in opened), running=int(bool(opened)),
                        state_code={0: 0, 1: 1, -1: 2}[direction])

        before = pins()
        inputs = dict(rst=reset, cmd_negative=neg, cmd_mask=mask, cmd_valid=valid, inhibit=inhibit, trip=trip)
        if reset or not valid or not before["cmd_ready"]:
            direction, opened = 0, set()
        else:
            direction = request
            opened = {i for i in range(w) if mask//(2**i) % 2 and
                      not any(v//(2**i) % 2 for v in (inhibit, trip))}
        return dict(inputs=inputs, before=before, expect=pins())

    initial = tick(reset=1)
    del initial["before"]
    yield initial
    yield tick(maximum)
    yield tick(maximum, neg=1)
    yield tick(maximum, neg=1)
    yield tick(maximum, neg=1, trip=maximum)
    yield tick(1)
    yield tick(1)
    yield tick(reset=1)

    def apply(mask, neg, inhibit, trip):
        row = tick(mask, neg, inhibit, trip)
        yield row
        if not row["before"]["cmd_ready"]:
            yield tick(mask, neg, inhibit, trip)

    for i in range(w):
        for neg in range(2):
            for inhibit, trip in ((0, 0), (1 << i, 0), (0, 1 << i)):
                yield from apply(1 << i, neg, inhibit, trip)
    if w <= 3:
        for pattern in range(2**(3*w+1)):
            yield from apply(pattern & maximum, pattern >> (3*w),
                             (pattern >> w) & maximum, (pattern >> (2*w)) & maximum)
    for _ in range(384):
        if not rng.randrange(5):
            yield tick(valid=0, reset=int(rng.randrange(5)==0))
        else:
            yield from apply(rng.getrandbits(w), rng.randrange(2), rng.getrandbits(w), rng.getrandbits(w))
    yield tick(valid=0)


def rows(top, parameters):
    return list({"Peak": peak, "Interlock": interlock}[top](*parameters))
