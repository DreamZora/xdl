"""Independent byte store indexed by (bank, row), no HDL or mux helpers."""
from itertools import product

from ...stage8b.storage.oracle import word


def stimulus(n):
    def pins(**overrides):
        return dict(rst=0, re=1, ra=0, we=0, wa=0, wdata=0, mask=255, rb=0, wb=0) | overrides

    yield pins(rst=1)
    for b, a in product(range(n), range(3)):
        yield pins(re=0, we=1, wb=b, wa=a, wdata=16*(b+1)+a)
    # Fixed fault prefix for N=3. Select 1, collide on 0, hold, then read back.
    yield pins(rb=1, we=1, wdata=0x55)
    yield pins(rb=0, re=0)
    yield pins(rb=0)
    yield pins(rb=n, wb=n, we=1, wdata=0xfe)
    yield pins()
    # Exercise the Cartesian product, including invalid codes on both buses.
    ids = range(1 << n.bit_length())
    for rb, wb, ra, wa in product(ids, ids, range(4), range(4)):
        yield pins(rb=rb, wb=wb, ra=ra, wa=wa, we=1, mask=(255, 15, 240, 0)[(ra+wb) % 4],
                   wdata=(rb*31 + wb*17 + ra*3 + wa*5) & 255)
    yield pins(rst=1, we=1, wdata=0x7a)
    for rb, ra in product(range(n), range(3)):
        yield pins(rb=rb, ra=ra)


def rows(group):
    n = group.n
    data = {}
    selected = None

    def outputs(rb):
        if selected is None:
            return None
        tap = selected[0] if group.mode == "fixed" else selected[rb] if rb < n else 0
        packed = int.from_bytes(bytes(selected), "little")
        return dict(tap=word(tap, 255), lanes=word(packed, (1 << (n*8))-1))

    samples = []
    for p in stimulus(n):
        before = outputs(p["rb"])
        if p["rst"]:
            selected = [0]*n
        else:
            if p["re"]:
                selected = [data[b, p["ra"]] for b in range(n)] if p["ra"] < 3 else [0]*n
            if p["we"] and p["wb"] < n and p["wa"] < 3:
                key = p["wb"], p["wa"]
                mask = p["mask"]
                if mask != 255 and key not in data:
                    raise ValueError("partial write before initialization")
                data[key] = (data.get(key, 0) & ~mask) | (p["wdata"] & mask)
        samples.append(dict(inputs=p, before=before, after=outputs(p["rb"])))
    return samples
