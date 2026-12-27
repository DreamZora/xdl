"""Per-bit Gray code oracle and two independently advancing sample histories."""
from collections import deque
from random import Random

SEED = 47006


def pins():
    yield dict(rst=1, advance=3, valid=3, words=65535)
    for advance, valid, value in [(3, 3, 0x55aa), (1, 3, 0x0102), (0, 3, 0x0304),
                                  (2, 2, 0xabcd), (3, 0, 0x1234), (3, 3, 0xff00)]:
        yield dict(rst=0, advance=advance, valid=valid, words=value)
    # Exercise every code in both lanes while their clocks are enabled.
    for n in range(256):
        yield dict(rst=0, advance=3, valid=3, words=((n*37+13) % 256)*256+n)
    rng = Random(SEED)
    for n in range(384):
        yield dict(rst=int(n in (0, 47, 119, 120, 289)), advance=rng.randrange(4),
                   valid=rng.randrange(4), words=rng.randrange(65536))
    for _ in range(2):
        yield dict(rst=0, advance=3, valid=0, words=0)


def code(value, width, invert):
    bits = [value >> i & 1 for i in range(width)] + [0]
    return sum(int((bits[i] != bits[i+1]) != invert) << i for i in range(width))


def rows(mode):
    invert = mode == "swap"
    histories = [deque([None, None], maxlen=2) for _ in range(2)]
    result = []
    for n, pin in enumerate(pins()):
        words = [pin["words"] >> i & 255 for i in (0, 8)]
        values = [code(x, 8, invert) for x in words]
        both = values[0] + 256*values[1]
        preview = sum(code(x, 5, invert) << (5*i) for i, x in enumerate(words))

        def observe():
            ready = sum((h[0] is not None) << i for i, h in enumerate(histories))
            saved = sum((h[0] or 0) << (8*i) for i, h in enumerate(histories))
            return dict(codes=both, mirror=both, preview=preview, ready=ready, saved=saved)

        row = dict(inputs=pin)
        if n:
            row["before"] = observe()
        for i, history in enumerate(histories):
            if pin["rst"]:
                history.extend([None, None])
            elif pin["advance"] >> i & 1:
                history.append(values[i] if pin["valid"] >> i & 1 else None)
        row["expect"] = observe()
        result.append(row)
    return result
