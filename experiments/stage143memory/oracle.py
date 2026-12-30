"""Integer reference for image reads; independent bit strings for the two-clock bank."""
from random import Random

from experiments.stage78lang import require, word

PATCH_INPUTS = dict(clk=1, rst=1, update=1, take=1, slot=2, addr=2, data=257, mask=257)
PATCH_OUTPUTS = dict(prior=257, refword=512, fresh=257, tap=257, sampled=1)
SNAP_INPUTS = dict(wr=1, rst=1, rd=1, clear_n=1, save=1, slot=2, item=512, mask=512, fetch=1, addr=2)


def initial(w):
    full = (1 << w) - 1
    return [(1 << (w - 1)) + 5, full // 3, full ^ 9]


def patch():
    """Both registered views arise from one table; the ROM sees the live address."""
    bank, rom = initial(257), initial(512)
    rng = Random(143)
    full = (1 << 257) - 1
    cross = sum(3 << i for i in (63, 127, 191, 255))
    state = {k: 'x' * w for k, w in PATCH_OUTPUTS.items() if k != 'refword'}
    for i in range(131):
        addr = (i - 1) % 4
        slot = addr if i % 3 else rng.randrange(4)
        data = 0 if i == 1 else rng.getrandbits(257)
        mask = (rng.getrandbits(257), cross, full, 0, 1 << 256)[i % 5]
        update, take, rst = int(i % 7 != 3), int(i % 11 != 6), int(i % 47 == 0)
        pins = dict(rst=rst, take=take, update=update, slot=slot, addr=addr, data=data, mask=mask)
        live = dict(refword=word(rom[addr] if addr < 3 else 0, 512))
        yield dict(pins, clk=0), state | live
        old = bank[addr] if addr < 3 else 0
        if not rst and update and slot < 3:
            bank[slot] = (bank[slot] & ~mask) | (data & mask)
        if rst:
            state = {k: '0' * len(v) for k, v in state.items()}
        elif take:
            state = dict(prior=word(old, 257), fresh=word(bank[addr] if addr < 3 else 0, 257),
                         tap=state['fresh'], sampled='1')
        else:
            state = dict(state, sampled='0')
        yield dict(pins, clk=1), state | live


def snapshot():
    """Feed stable inputs before each edge. Each stored bit starts independently unknown."""
    full = (1 << 512) - 1
    high = 1 << 511
    partial = high | sum(3 << i for i in range(63, 511, 64))
    rng = Random(512)
    bank = [['x'] * 512 for _ in range(3)]
    q = 'x' * 512

    def cycle(clocks, *, slot=0, addr=0, mask=full, item=0, rst=0, clear_n=1, fetch=1, save=1):
        nonlocal q
        w, r = int('w' in clocks), int('r' in clocks)
        pins = dict(rst=rst, clear_n=clear_n, save=save, slot=slot,
                    item=item, mask=mask, addr=addr, fetch=fetch)
        yield dict(pins, wr=0, rd=1), dict(sample=q)
        if w and save and not rst and mask and slot < 3:
            require(not (r and fetch and clear_n and addr == slot), 'unplanned collision')
            for bit in range(512):
                if mask >> bit & 1:
                    bank[slot][bit] = str(item >> bit & 1)
        if r and not clear_n:
            q = '0' * 512
        elif r and fetch:
            q = ''.join(reversed(bank[addr])) if addr < 3 else '0' * 512
        yield dict(pins, wr=w, rd=1-r), dict(sample=q)

    yield from cycle('wr', rst=1, clear_n=0)
    yield from cycle('wr', mask=0)  # Collision injection changes bit 511 only.
    yield from cycle('w', item=high | (1 << 127), mask=partial)
    yield from cycle('r')
    yield from cycle('wr', clear_n=0, item=full, mask=full ^ partial)
    yield from cycle('wr', rst=1)
    for i in range(101):
        slot = rng.randrange(4)
        yield from cycle(('wr', 'r', 'w', '')[i % 4], slot=slot, addr=(slot + 1) % 4,
                         item=rng.getrandbits(512), mask=rng.getrandbits(512),
                         fetch=int(i % 7 != 3), save=int(i % 11 != 2),
                         rst=int(i % 23 == 1), clear_n=int(i % 17 != 9))
    for addr in range(3):
        yield from cycle('r', addr=addr)
