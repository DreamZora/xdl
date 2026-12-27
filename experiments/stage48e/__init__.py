"""Independent reference values for library components and both callers."""
from itertools import product
from random import Random

from ..stage13.cases import Case

WIDTHS = (1, 3, 17, 64, 65, 129)


def data(w):
    if w <= 3:
        return range(2**w)
    rng = Random(w)
    return [0, 1, 2**(w-1), 2**w-1, *(rng.getrandbits(w) for _ in range(6))]


def distances(w, k, last):
    if w <= 3 and k <= 4:
        return range(2**k)
    return sorted(v for v in {0, 1, last, last+1, w, w+1, 2**(k-1), 2**(k-1)+1, 2**k-1}
                  if v < 2**k)


def attenuate(x, w, amount, signed=True):
    negative = signed and x >= 2**(w-1)
    return ((x - negative * 2**w) // 2**min(w, amount)) % 2**w


def shifts(w, k):
    rows = []
    for x, n, sign in [(2**(w-1), 1, 1), *product(data(w), distances(w, k, w-1), [0, 1])]:
        rows.append((dict(data_in=x, amount=n, arithmetic=sign),
                     dict(left=x * 2**min(w, n) % 2**w, right=attenuate(x, w, n, sign))))
    return Case("XWideShift", dict(W=w, K=k), dict(data_in=w, amount=k, arithmetic=1),
                dict(left=w, right=w), rows)


def rotated(x, w, n):
    return sum(((x >> i) & 1) << ((i+n) % w) for i in range(w))


def rotations(w, k):
    rows = []
    for x, n in [(1, 2**(k-1)), *product(data(w), distances(w, k, w-1))]:
        delta = n if n < w else 0
        rows.append((dict(data_in=x, amount=n),
                     dict(valid=int(n < w), left=rotated(x, w, delta), right=rotated(x, w, -delta))))
    return Case("XRotate", dict(W=w, K=k), dict(data_in=w, amount=k),
                dict(valid=1, left=w, right=w), rows)


def bits(x, w):
    return [(x >> i) & 1 for i in range(w)]


def pack(seq):
    return sum(b << i for i, b in enumerate(seq))


def windows(w, n, k):
    rows = []
    patches = range(2**n) if w <= 3 else [0, 2**n-1, (2**n-1)//3]
    cases = product(data(w), distances(w, k, w-n), patches)
    lead = [(2**w-1, w-n+1, 0)] if w-n+1 < 2**k else []
    for x, start, patch in [*lead, *cases]:
        ok = start + n <= w
        word = bits(x, w)
        old = pack(word[start:start+n]) if ok else 0
        if ok:
            word[start:start+n] = bits(patch, n)
        rows.append((dict(data_in=x, offset=start, replacement=patch),
                     dict(valid=int(ok), extracted=old, updated=pack(word))))
    return Case("XWindow", dict(W=w, N=n, K=k), dict(data_in=w, offset=k, replacement=n),
                dict(valid=1, extracted=n, updated=w), rows)


def meter(w, n):
    rows = []
    rng = Random(1848)
    k, a = w.bit_length(), n.bit_length()
    samples = [(2**w-1, w-1, 0, 1), (1, w, 0, 1), (7, 1, w-n+1, 2)]
    samples += [tuple(rng.getrandbits(b) for b in (w, k, k, a)) for _ in range(768)]
    for frame, origin, tap, atten in samples:
        buf = bits(frame, w)
        ok = origin < w and tap+n <= w
        if ok:
            pos = [(origin+tap+i) % w for i in range(n)]
            sample = pack(buf[i] for i in pos)
            new = attenuate(sample, n, atten)
            for i, bit in zip(pos, bits(new, n), strict=True):
                buf[i] = bit
        rows.append((dict(frame=frame, origin=origin, tap=tap, attenuation=atten),
                     dict(valid=int(ok), corrected=pack(buf))))
    return Case("CircularMeter", dict(W=w, N=n), dict(frame=w, origin=k, tap=k, attenuation=a),
                dict(valid=1, corrected=w), rows)


def dispatch(w):
    rows = []
    rng = Random(4818)
    k = w.bit_length()
    widths = dict(rst=1, hold=1, patch=1, request=1, slot=k, cursor=k, span=k)
    pins = [(1, 0, 0, 0, 0, 0, 0), (0, 0, 1, 1, w-1, 0, 0), (0, 0, 0, 0, 0, w-1, 1)]
    pins += [(int(i % 137 == 0), int(i % 5 == 0), 1, rng.randrange(2), rng.randrange(w+1),
              rng.randrange(w+1), rng.choice([0, 1, 3, w, w+1])) for i in range(1024)]
    pending = set()
    for rst, hold, patch, request, slot, cursor, span in pins:
        def outputs(state):
            updated = state.copy()
            if patch and slot < w and not hold:
                (updated.add if request else updated.discard)(slot)
            eligible = {(cursor+i) % w for i in range(span)} if not hold and cursor < w else set()
            granted = eligible & updated
            signals = dict(pending=sum(2**i for i in state), grant=sum(2**i for i in granted))
            return signals, updated - granted

        before, waiting = outputs(pending)
        pending = set() if rst else waiting
        after, _ = outputs(pending)
        rows.append((dict(rst=rst, hold=hold, patch=patch, request=request,
                          slot=slot, cursor=cursor, span=span), after, before))
    return Case("DispatchRing", dict(W=w), dict(clk=1, **widths),
                dict(pending=w, grant=w), rows, w)


def cases():
    for w in WIDTHS:
        k = w.bit_length()
        yield shifts(w, k)
        yield rotations(w, k)
        for n in sorted({1, min(w, 5), w}):
            yield windows(w, n, k)
    yield shifts(17, 1)
    yield shifts(17, 129)
    yield rotations(17, 129)
    yield rotations(64, 6)
    yield windows(17, 5, 129)
    yield windows(17, 5, 4)
    for w in (17, 65):
        yield meter(w, 5 if w == 17 else 9)
        yield dispatch(w)
