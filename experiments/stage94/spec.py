"""Frozen independent models. Inputs are port-bit patterns, not signed Python values."""
from collections import deque
from random import Random

FIFO = {"fifo0": (8, 2, False), "fifo1": (17, 3, False), "fifo2": (17, 3, True)}
MAC = {"mac0": (5, 2, 1), "mac1": (9, 4, 2)}
ARB = {"arb0": 2, "arb1": 5}
ARRAY = {"array0": (4, 4), "array1": (3, 5)}
BUS = {"bus0": (32, 2), "bus1": (64, 3)}
IDS = (*FIFO, *MAC, *ARB, "cdc", *ARRAY, *BUS)


def ports(key):
    if key in FIFO:
        w, _, _ = FIFO[key]
        return dict(clk=1, rst=1, vi=1, di=w, ro=1), dict(ri=1, vo=1, dout=w)
    if key in MAC:
        w, _, _ = MAC[key]
        return dict(clk=1, rst=1, en=1, vi=1, xa=w, xb=w, bias=2*w+1), dict(vo=1, dout=w+2)
    if key in ARB:
        return dict(clk=1, rst=1, req=ARB[key], ro=1), dict(grant=ARB[key])
    if key == "cdc":
        return dict(clk_src=1, clk_dst=1, rst_n=1, vi=1, ro=1), dict(ri=1, vo=1)
    if key in ARRAY:
        r, c = ARRAY[key]
        return dict(lhs=6*r, rhs=6*c, col=3), dict(partial=6*r*c, total=7*r*c, picked=7*r, hit=1)
    return dict(clk=1, rst=1, req=1, wr=1, addr=8, wd=8, allow=1), dict(ack=1, err=1, rd=8, irq=1)


def fifo(w, depth, replace):
    q = deque()
    rng = Random(9401)
    pending = None
    for i in range(256):
        rst = int(i in (0, 131))
        ro = int(i >= 6 and (i < 15 or i >= 240 or rng.randrange(2)))
        if rst:
            pending = None
        elif pending is None and (i < 16 or (i < 224 and rng.randrange(3))):
            pending = rng.randrange(1 << w)

        def observe():
            ri = int(len(q) < depth or (replace and ro))
            return dict(ri=ri, vo=int(bool(q)), dout=q[0] if q else 0)

        inputs = dict(rst=rst, vi=int(pending is not None), di=pending or 0, ro=ro)
        before = observe()
        if rst:
            q.clear()
        else:
            if q and ro:
                q.popleft()
            if pending is not None and before["ri"]:
                q.append(pending)
                pending = None
        assert len(q) <= depth
        yield inputs, before if i else None, observe()
    assert not q and pending is None


def mac(w, shift, latency):
    rng = Random(9402)
    lim = 1 << (w-1)
    probes = [(x, y, b) for x in (-lim, -1, 0, 1, lim-1) for y in (-lim, -1, 1, lim-1)
              for b in (-(1 << (2*w)), -(1 << (shift-1)), 0, 1 << (shift-1), (1 << (2*w))-1)]
    pipeline = deque([(0, 0)] * latency, maxlen=latency)

    def observe():
        vi, result = pipeline[0]
        return dict(vo=vi, dout=result)

    for i in range(256):
        rst = int(i in (0, 133))
        en = int(1 <= i <= len(probes) or rng.randrange(4) > 0)
        vi = int(1 <= i <= len(probes) or rng.randrange(3) > 0)
        if 1 <= i <= len(probes):
            x, y, b = probes[i-1]
        else:
            x, y = (rng.randrange(-lim, lim) for _ in range(2))
            b = rng.randrange(-(1 << (2*w)), 1 << (2*w))
        inputs = dict(rst=rst, en=en, vi=vi, xa=x % (1 << w), xb=y % (1 << w),
                      bias=b % (1 << (2*w+1)))
        before = observe()
        if rst:
            pipeline = deque([(0, 0)] * latency, maxlen=latency)
        elif en:
            pipeline.append((vi, ((x*y + b) // (1 << shift)) % (1 << (w+2))))
        yield inputs, before if i else None, observe()


def arb(n):
    rng = Random(9403)
    pending = 0
    order = deque(range(n))
    locked = None

    def observe():
        if locked is not None:
            return dict(grant=1 << locked)
        return dict(grant=next((1 << j for j in order if req >> j & 1), 0))

    for i in range(256):
        rst = int(i in (0, 139))
        if rst:
            pending = 0
        more = {1: 2, 2: 1, 3: 0}.get(i, rng.randrange(1 << n) if 32 <= i < 220 else 0)
        req = pending | more if not 4 <= i < 32 else (1 << n)-1
        ro = 0 if i in (1, 2) else 1 if i < 32 or i >= 220 else rng.randrange(2)
        inputs = dict(rst=rst, req=req, ro=ro)
        before = observe()
        g = before["grant"]
        if rst:
            order, locked = deque(range(n)), None
        elif g and ro:
            order.rotate(-order.index(g.bit_length()-1)-1)
            pending, locked = req ^ g, None
        elif g:
            pending, locked = req, g.bit_length()-1
        yield inputs, before if i else None, observe()
    assert not pending


def cdc():
    """Absolute accepted counts, never a toggle circuit. Clocks mark requested rising edges."""
    for ps, pd, phase in ((2, 5, 0), (5, 2, 1)):
        ticks = [0, 0]
        sent = received = 0
        # At each local edge remember the other domain's previously completed transactions.
        history = [deque([(0, 0)] * 2, maxlen=2) for _ in ticks]

        def observe():
            return dict(ri=int(ticks[0] >= 2 and history[0][0][0] >= 2 and sent == history[0][0][1]),
                        vo=int(ticks[1] >= 2 and history[1][0][0] >= 2 and received < history[1][0][1]))

        for i in range(768):
            src = int(i % ps == 0 and not 218 <= i < 254)
            dst = int(i % pd == phase and not 110 <= i < 181)
            rst_n = int(i not in (0, 1, 2, 274, 275))
            vi = int(i < 684)
            ro = int(i % 11 not in (2, 3, 4, 5) or i >= 684)
            inputs = dict(clk_src=src, clk_dst=dst, rst_n=rst_n, vi=vi, ro=ro)
            if not rst_n:
                ticks = [0, 0]
                sent = received = 0
                history = [deque([(0, 0)] * 2, maxlen=2) for _ in ticks]
            before = observe()
            if rst_n:
                if src and ticks[0] >= 2:
                    history[0].append((ticks[1], received))
                if dst and ticks[1] >= 2:
                    history[1].append((ticks[0], sent))
                ticks[0] += src
                ticks[1] += dst
                sent += src * vi * before["ri"]
                received += dst * ro * before["vo"]
            assert 0 <= sent - received <= 1
            yield inputs, before, observe()
        assert received == sent > 0


def pack(bits, items):
    return sum(value << (bits*i) for i, value in enumerate(items))


def array(r, c):
    rng = Random(9404)
    probes = []
    for i in range(r):
        for j in range(c):
            for k in range(2):
                probes.append((1 << (3*(2*i+k)), 1 << (3*(k*c+j)), j))
    probes.extend(((1 << (6*r))-1, (1 << (6*c))-1, j) for j in range(8))
    probes.extend((rng.getrandbits(6*r), rng.getrandbits(6*c), j % 8) for j in range(128))
    for lhs, rhs, col in probes:
        a = [[(lhs >> (3*(2*i+k))) & 7 for k in range(2)] for i in range(r)]
        b = [[(rhs >> (3*(k*c+j))) & 7 for j in range(c)] for k in range(2)]
        partial = [row[0] * b[0][j] for row in a for j in range(c)]
        total = [sum(x*y for x, y in zip(row, column)) for row in a for column in zip(*b)]
        obs = dict(partial=pack(6, partial), total=pack(7, total), hit=int(col < c),
                   picked=pack(7, total[col::c]) if col < c else 0)
        yield dict(lhs=lhs, rhs=rhs, col=col), obs, obs


def bus(base, n):
    rng = Random(9405)
    slots = {base+4*i: 0 for i in range(n)}
    probes = [(0, 0, 0, 0, 0)]
    for wr in (1, 0, 0):
        for i, a in enumerate(slots):
            probes.extend((1, wr, a, (i+1)*17, allow) for allow in (0, 1))
    probes.extend((1, a % 2, a, a, 1) for a in range(256))
    probes.extend((rng.randrange(2), rng.randrange(2), rng.choice(list(slots)),
                   rng.randrange(256), rng.randrange(2)) for _ in range(128))
    for i, (req, wr, addr, wd, allow) in enumerate(probes):
        rst = int(i in (0, 319))
        inputs = dict(rst=rst, req=req, wr=wr, addr=addr, wd=wd, allow=allow)
        ack = req & allow

        def observe():
            return dict(ack=ack, err=int(ack and addr not in slots), irq=int(any(slots.values())),
                        rd=slots.get(addr, 0) if ack and not wr else 0)

        before = observe()
        if rst:
            slots = dict.fromkeys(slots, 0)
        elif ack and addr in slots:
            slots[addr] = wd if wr else 0
        yield inputs, before if i else None, observe()


def cases(key):
    if key in FIFO:
        return fifo(*FIFO[key])
    if key in MAC:
        return mac(*MAC[key])
    if key in ARB:
        return arb(ARB[key])
    if key == "cdc":
        return cdc()
    if key in ARRAY:
        return array(*ARRAY[key])
    return bus(*BUS[key])
