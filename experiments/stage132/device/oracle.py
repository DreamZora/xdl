"""Byte-addressed capture and little-endian readout, independent of physical packing."""
from collections import Counter

from experiments.stage36a.oracle import require


def stimulus():
    def pulse(wc, rc, *, wa=0, wd=0, mask=255, we=1, wrst=0, ra=0, re=1, rrst=0):
        return dict(wc=wc, wrst=wrst, we=we, wa=wa, wd=wd, mask=mask,
                    rc=rc, rrst=rrst, re=re, ra=ra)

    yield pulse(1, 1, wrst=1, rrst=1)
    # The idle domain continues to request the same row. No edge, no action.
    for i in range(512):
        yield pulse(1, 0, wa=i, wd=(53*i + 11*(i >> 3) + 0x6d) & 255, ra=i//2)
    for i in reversed(range(256)):
        yield pulse(0, 1, wa=2*i, ra=i)
    # One bit at a time in both lanes. Read back with the writer stopped.
    for i in range(16):
        yield pulse(1, 1, wa=34 + i//8, wd=255 if i % 2 else 0, mask=1 << (i % 8),
                    ra=17, re=0)
        yield pulse(0, 1, wa=34 + i//8, ra=17)

    # The same address is safe with a disabled write, zero mask or writer reset.
    yield pulse(1, 1, wa=34, wd=0xff, ra=17, we=0)
    yield pulse(1, 1, wa=35, wd=0xff, ra=17, mask=0)
    yield pulse(1, 1, wa=35, wd=0xff, ra=17, wrst=1)
    yield pulse(1, 1, wa=511, wd=0xbd, ra=0, rrst=1)
    yield pulse(0, 1, ra=255)
    # Update odd and even bytes while a different row is being streamed.
    for i in range(512):
        yield pulse(1, 1, wa=i, wd=(0x79*i) & 255, mask=0xf0 if i & 2 else 0x0f,
                    ra=(i//2 + 79) & 255)
    for i in range(256):
        yield pulse(0, 1, wa=2*i + 1, ra=i)


def reference():
    data = {}
    q = None
    counts = Counter()
    rows = []
    for p in stimulus():
        rows.append(dict(inputs=dict(p, wc=0, rc=0), expect=dict(q=q)))
        write = p['wc'] and p['we'] and not p['wrst'] and p['mask']
        read = p['rc'] and p['re'] and not p['rrst']
        addr = 2*p['ra']
        if read and write:
            require(p['wa'] not in (addr, addr + 1), 'forbidden access in stimulus')
            counts['parallel'] += 1
        if p['rc'] and p['rrst']:
            q = 0
        elif read:
            q = int.from_bytes(bytes([data[addr], data[addr + 1]]), 'little')
            counts['reads'] += 1
        elif p['rc']:
            counts['held_reads'] += 1
        if write:
            i = p['wa']
            # A partial update may only follow a full write in this workload.
            data[i] = p['wd'] if write == 255 else (data[i] & ~write) | (p['wd'] & write)
            counts['writes'] += 1
            counts['partial'] += int(write != 255)
        counts['write_edges'] += p['wc']
        counts['read_edges'] += p['rc']
        rows.append(dict(inputs=p, expect=dict(q=q)))
    return rows, dict(counts, events=len(rows))
