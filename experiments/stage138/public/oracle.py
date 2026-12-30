"""Independent masked-word model. No banks, replication or ownership tags."""
from collections import Counter
from random import Random


def widths(rgb):
    return (dict(rst=1, re=2, we=2, ra=4 if rgb else 8, wa=8 if rgb else 4,
                 data=16 if rgb else 24, mask=2 if rgb else 12),
            dict(grant=2, collision=1, q=48 if rgb else 8))


def pack(a, b, width):
    return a | (b << width)


def vectors(rgb, parallel):
    # RGB: planar updates to nine channels. FIR: two readers address nine taps.
    bits = 8 if rgb else 2
    read = 3 if rgb else 2
    write = 1 if rgb else 6
    memory = [None] * (9 if rgb else 18)
    active = [0] * (2 * read)
    word = (1 << bits) - 1
    mask_bits = (1 << write) - 1
    last = 1
    rows = []
    counts = Counter()
    rng = Random(138)
    pins, _ = widths(rgb)

    def cycle(ra=(0, 0), wa=(0, 0), data=(0, 0), masks=(0, 0), re=3, we=3, rst=0):
        nonlocal last
        inputs = dict(rst=rst, re=re, we=we, ra=pack(*ra, pins["ra"] // 2),
                      wa=pack(*wa, pins["wa"] // 2), data=pack(*data, write * bits),
                      mask=pack(*masks, write))
        requests = []
        for i in (0, 1):
            on = not rst and we & (1 << i)
            counts["write_oob"] += int(bool(on) and wa[i] * write >= len(memory))
            counts["empty_mask"] += int(bool(on) and not masks[i])
            requests.append({wa[i] * write + j: data[i] >> (j * bits) & word
                             for j in range(write) if on and wa[i] * write < len(memory)
                             and masks[i] & (1 << j)})
        collision = not requests[0].keys().isdisjoint(requests[1])
        pending = [i for i in (0, 1) if requests[i]]

        def winners():
            if parallel:
                return [] if collision else pending
            return [1-last] if len(pending) == 2 else pending

        def output():
            valid = {j: v for j, v in enumerate(active) if v is not None}
            return dict(grant=dict(value=sum(1 << i for i in winners()), known=3),
                        collision=dict(value=int(collision), known=1),
                        q=dict(value=sum(v << (j * bits) for j, v in valid.items()),
                               known=sum(word << (j * bits) for j in valid)))

        before = output() if rows else None
        grants = winners()
        counts["collision"] += collision
        counts["both"] += len(grants) == 2
        ratio = 3 if rgb else 1
        counts["same_row"] += int(len(grants) == 2 and wa[0] // ratio == wa[1] // ratio)
        if rst:
            active[:] = [0] * len(active)
            last = 1
            counts["reset"] += 1
        else:
            for i in (0, 1):
                if not re & (1 << i):
                    counts[f"hold_{i}"] += 1
                    continue
                start = read * ra[i]
                counts["read_oob"] += start >= len(memory)
                active[read*i:read*(i+1)] = (memory[start:start+read]
                                             if start < len(memory) else [0] * read)
                if any(set(requests[w]).intersection(range(start, start + read)) for w in grants):
                    counts["read_before_write"] += 1
            for i in grants:
                counts[f"grant_{i}"] += 1
                last = i
                for pos, value in requests[i].items():
                    memory[pos] = value
                    counts["updated_grains"] += 1
            counts["partial_unknown"] += any(x is None for x in active) and any(x is not None for x in active)
        rows.append(dict(inputs=inputs, before=before, after=output()))
        return [i for i in pending if i not in grants]

    def transfer(ra, wa, data, masks, re=3, we=3):
        # Only blocked requests retry. A conflicting pair in parallel mode must be split.
        for i in cycle(ra, wa, data, masks, re, we):
            counts["retry"] += 1
            if cycle(ra, wa, data, masks, 0, 1 << i):
                raise ValueError(f"unaccepted retry on writer {i}")

    full = (mask_bits, mask_bits)
    cycle(rst=1, masks=full)
    if rgb:
        transfer((0, 0), (0, 1), data=(0x12, 0x34), masks=full, re=0)
        transfer((0, 0), (2, 3), data=(0x56, 0x78), masks=full, re=0)
        transfer((0, 0), (0, 2), data=(0xAB, 0xCD), masks=full)
        transfer((0, 0), (2, 2), (0x55, 0x66), full, re=2)
    else:
        transfer((0, 0), (0, 1), (0x123, 0x456), full, re=0)
        transfer((2, 3), (0, 0), (0x234, 0xABA), (3, 60))
        transfer((0, 4), (1, 1), (0x800, 0x400), full, re=1)
    cycle(re=3)
    # Probe a partially initialized word before the sweep writes all locations.
    if rgb:
        cycle((1, 0))
    else:
        cycle(wa=(2, 0), data=(2, 0), masks=(1, 0), re=0)
        cycle((6, 5))
    for i in range(len(memory) // write):
        cycle(wa=(i, 0), data=(rng.getrandbits(write*bits), 0), masks=full, re=0, we=1)
    # All encoded write-address pairs, every read address and all masks. For
    # FIR make each possible pair of masks compete on a single shared row.
    for j in range(1024 if rgb else 4096):
        if j % 227 == 0:
            cycle(masks=full, rst=1)
        rmax = 1 << (pins["ra"] // 2)
        wmax = 1 << (pins["wa"] // 2)
        wa = (j % wmax, j // wmax % wmax) if rgb else (j % 3, j % 3)
        masks = (j // 256 & 1, j // 512) if rgb else (j % 64, j // 64)
        transfer((j % rmax, j // rmax % rmax), wa,
                 (rng.getrandbits(write*bits), rng.getrandbits(write*bits)), masks, rng.randrange(4))
    for i in range(256):
        transfer((rng.randrange(rmax), rng.randrange(rmax)), (rng.randrange(wmax), rng.randrange(wmax)),
                 (rng.getrandbits(write*bits), rng.getrandbits(write*bits)),
                 (rng.randrange(mask_bits + 1), rng.randrange(mask_bits + 1)),
                 rng.randrange(4), rng.randrange(4))
    cycle(rst=1, masks=full)
    for i in range(len(memory) // read):
        cycle((i, len(memory) // read - 1 - i))
    return rows, dict(counts, cycles=len(rows))
