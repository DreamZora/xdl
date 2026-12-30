"""Independent state oracles. Entries are tuples, not chained bit updates."""
from random import Random


def board(n):
    inputs = dict(clk=1, rst=1, pause=1, mirror=1, load=n, raw=n*8,
                  erase=1, slot=n.bit_length())
    outputs = dict(display=n*8, last_late=1)
    blank = (0, 0, 0)
    held = [blank] * n
    rng = Random(1440 + n)
    full = (1 << n) - 1

    def view():
        codes = bytes(v * 128 + g * 8 + s % 8 for v, g, s in held)
        valid, _, skew = held[-1]
        return dict(display=int.from_bytes(codes, 'little'),
                    last_late=int(valid and skew < 0))

    rows = []
    for k in range(257):
        tickets = [(rng.randrange(2), rng.randrange(16), rng.randrange(-4, 4)) for _ in held]
        if k == 1:
            tickets = [(1, i % 16, (i % 5) - 4) for i in range(n)]
        data = sum((v * 128 + g * 8 + s % 8) << (8*i) for i, (v, g, s) in enumerate(tickets))
        swap, go, clear, slot, load = [
            (1, 1, 1, 0, full), (0, 1, 0, 0, full), (1, 1, 0, 0, 0),
            (1, 0, 1, 0, full), (1, 1, 1, n-1, full), (1, 1, 1, n, 0),
        ][k] if k < 6 else (rng.randrange(2), rng.randrange(2), rng.randrange(2),
                            rng.randrange(1 << n.bit_length()), rng.randrange(1 << n))
        rst = int(k % 67 == 0)
        row = dict(inputs=dict(rst=rst, pause=1-go, mirror=swap, load=load,
                               raw=data, erase=clear, slot=slot))
        if rows:
            row['before'] = view()
        if go:
            if swap:
                held.reverse()
            for i, ticket in enumerate(tickets):
                if load & (1 << i):
                    held[i] = ticket
        if clear and slot < n:
            held[slot] = blank
        if rst:
            held = [blank] * n
        rows.append(dict(row, expect=view()))
    return inputs, outputs, rows


FAULTS = {
    'identity': ('Ticket.zero', 'Shadow.zero', 'E_TYPE'),
    'mirror': ('held[N - 1 - i]', 'held[i]', 'E_MISMATCH'),
    'priority': ('erase ? cleared', '(erase & !pause) ? cleared', 'E_MISMATCH'),
    'sign': ('skew < 0', 'skew > 0', 'E_MISMATCH'),
}


def panel(n, public=False):
    inputs = dict(clk=1, rst=1, freeze=1, flip=1, raw=n*6, blank=n, load=n)
    outputs = dict(pixels=n*6)
    rng = Random(1441 if public else 2000 + n)
    current = [0] * n
    rows = []

    def screen():
        return dict(pixels=sum(v << (6*i) for i, v in enumerate(current)))

    for k in range(8 if public else 257):
        pixels = [rng.randrange(1, 64) for _ in current]
        full = (1 << n) - 1
        stop, reverse, wipe, accept = [
            (0, 1, 0, full), (0, 0, 0, full), (1, 1, 1, full), (0, 1, 0, full),
            (0, 1, 0, 1), (0, 1, full ^ 1, 0), (1, 0, full, full), (0, 0, 0, full),
        ][k] if k < 8 else (rng.randrange(2), rng.randrange(2), rng.getrandbits(n), rng.getrandbits(n))
        pins = dict(rst=int(k % 47 == 0), freeze=stop, flip=reverse, blank=wipe, load=accept,
                    raw=sum(v << (6*i) for i, v in enumerate(pixels)))
        row = dict(inputs=pins)
        if rows:
            row['before'] = screen()
        if reverse:
            pixels.reverse()
        if not stop:
            for i, value in enumerate(pixels):
                if accept & (1 << i):
                    current[i] = value
        for i in range(n):
            if pins['rst'] or wipe & (1 << i):
                current[i] = 0
        rows.append(dict(row, expect=screen()))
    return inputs, outputs, rows
