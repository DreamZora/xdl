"""Physical samples and transactions for a two-sensor calibration window."""
from random import Random

MASK = 2**32 - 1
ADDR = dict(gain=16, limit=20, arrival=24, front=40, rear=44)


def sequence(edit=False):
    index = 0
    random = Random(6417 if edit else 4221)

    def cycle(addr, data=None, strobes=15, a=0, b=0, *, reset=False, wait=False):
        nonlocal index
        index += 1
        return dict(addr=addr, data=data, strobes=strobes, reset=reset, wait=wait,
                    a=a, b=b, front=index * 271, rear=MASK-index * 127)

    yield cycle(0, reset=True)
    if edit:
        yield cycle(40)
        yield cycle(0)
        for i in range(16):
            yield cycle(44, random.getrandbits(32), i)
            yield cycle(44)
            yield cycle(48, a=1 << i)
            yield cycle(48, 1 << i)
            yield cycle(48)
            yield cycle(40, MASK, i)
            yield cycle(40)
            yield cycle(0, reset=True)
        return
    yield cycle(40)
    yield cycle(44)
    yield cycle(16, 23, wait=True, a=MASK, b=15)
    yield cycle(16, 23, wait=True, a=4, b=64)
    yield cycle(16, 23, a=0, b=16)
    yield cycle(20, 3, a=2)
    yield cycle(20)
    yield cycle(24, wait=True, b=8)
    yield cycle(24, b=4)
    yield cycle(24)
    yield cycle(24)
    yield cycle(16, 22, wait=True)
    yield cycle(16, 22, reset=True, a=MASK, b=MASK)
    yield cycle(16)
    yield cycle(20)
    yield cycle(24)
    for i in range(16):
        yield cycle(16, random.getrandbits(32), i, a=MASK, b=MASK)
        yield cycle(16)
        yield cycle(20, 0xC3C39FA5, i, a=0x8)
        yield cycle(20)
        yield cycle(24, MASK, i)
        yield cycle(24)
        yield cycle(24)
    for addr in [0, 15, 17, 18, 19, 21, 25, 28, 39, 40, 44, 48, 255]:
        yield cycle(addr, MASK)
        yield cycle(addr)
    for i in range(128):
        address = random.choice([*ADDR.values(), 1, 19, 28, 255])
        write = random.getrandbits(32) if random.randrange(2) else None
        mask = random.randrange(16)
        for delay in range(random.randrange(4), -1, -1):
            yield cycle(address, write, mask, random.getrandbits(32), random.getrandbits(32),
                        wait=delay > 0, reset=i % 21 == 0 and delay == 0)
