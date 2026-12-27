"""Recover full, local input/expect vectors from the unmodified datapath."""
from contextlib import ExitStack
from itertools import product
import json

from .build import BASE, BLOCKS, digest

WORK = BASE/"units"
INTERFACE = {
    "bank": (dict(enable=1, addr=14, bank=5), dict(even=1, odd=1)),
    "mask": (dict(count=7), dict(lanes=8)),
    "dot": (dict(data_in=64, weights=64, data_nonzero=8, weight_nonzero=8,
                 data_valid=8, weight_valid=8), dict(total=19, valid=1)),
    "sum": (dict(contribution=22, partial=34, include_partial=1), dict(total=35)),
    "dc": (dict(start=1, batch_end=1, channel_end=1, atom_end=1, selection_end=1,
                origin=61, grain=61, batch=61, surface=61, current=61, atom=14,
                grain_step=41, batch_step=29, surface_step=29),
           dict(next_grain=61, next_batch=61, next_channel=61, next_base=61, address=61)),
    "wt": (dict(active=1, base=61, previous=61), dict(address=61)),
    "dl": (dict(start=1, dummy=1, valid=1, force_read=1, banks=5, previous=14,
                base=14, channels=14, rows=14, columns=14), dict(fetch=1, address=14)),
}
MODULES = dict(BLOCKS, dc="N5ReadData", wt="N5ReadWeight", dl="N5Feature")
EXPECTED = dict(bank=52512, mask=25782, dot=367500, sum=367500)


def captured(kind, fields):
    """Two bank instances per real write, including an unselected neighbor."""
    v = list(map(lambda s: int(s, 16), fields))
    if kind == "bank":
        for index in (0, 4):
            enable, addr, _, pairs = v[index:index+4]
            if enable:
                for bank in (addr >> 9, (addr >> 9) ^ 1):
                    bits = pairs >> (2*bank)
                    yield (1, addr, bank), (bits & 1, (bits >> 1) & 1)
    elif kind == "mask":
        yield v[:1], v[1:2]
    elif kind == "dot" and v[7]:
        yield v[:6], v[6:8]
    elif kind == "sum" and v[3]:
        yield v[:3], v[4:5]


def directed():
    """Small independent boundary cases for the CDMA and CSC address logic."""
    mask = (1 << 61)-1
    for end in (0, mask-3):
        for flags in product((0, 1), repeat=5):
            start, be, ce, ae, se = flags
            p = (23, end, end | 1, end | 2, end | 3, 15, 64, 17, 7)
            origin, grain, batch, channel, base, atom, dg, db, ds = p
            g, b, c, n = grain+dg, batch+db, channel+ds, base+ds
            if se:
                n = channel
            if ae:
                n = c
            if ce:
                c = b
                if ae:
                    n = b
            if be:
                b = g
                if ce:
                    c = g
                    if ae:
                        n = g
            if start:
                g = b = c = n = origin
            yield "dc", flags+p, tuple(x & mask for x in (g, b, c, n, base+atom))
    for valid, prior in product((0, 1), (0, 1, 7, 8, 17, mask)):
        yield "wt", (valid, 9, prior), (((prior + 8) & ~7 & mask) if valid else 9,)
    for flags in product((0, 1), repeat=4):
        start, dummy, valid, force = flags
        for previous, base, channel, row, column in ((0, 0, 0, 0, 0), (3, 508, 2, 4, 1),
                                                   (5, 4, 2, 0, 1), (7, 4, 2, 0, 1)):
            target = 16383 if start or dummy else (base + channel + row + column) % 512
            fetch = int(valid and (force or previous != target))
            yield "dl", flags+(1, previous, base, channel, row, column), (fetch, target)


def export():
    path = BASE/"fpga.log"
    if digest(path) != "53fc3da494f0fcc2e9c49ce04ea73cdb9c480c0aa274d9929e4340ae37b17bf7":
        raise ValueError("reference trace changed")
    WORK.mkdir(exist_ok=True)
    size = dict.fromkeys(INTERFACE, 0)
    with ExitStack() as stack:
        files = {}
        for key in INTERFACE:
            folder = WORK/key
            folder.mkdir(exist_ok=True)
            files[key] = [stack.enter_context((folder/name).open("w"))
                          for name in ("vectors.jsonl", "where.txt")]

        def record(name, pos, pins, result):
            inputs, outputs = INTERFACE[name]
            v = dict(inputs=dict(zip(inputs, pins, strict=True)), expect=dict(zip(outputs, result, strict=True)))
            files[name][0].write(json.dumps(v, separators=(",", ":"))+"\n")
            files[name][1].write(pos+"\n")
            size[name] += 1

        with path.open() as log:
            for line in log:
                if not line.startswith(("N5 bank ", "N5 mask ", "N5 dot ", "N5 sum ")):
                    continue
                _, kind, tick, instance, *fields = line.split()
                for pins, result in captured(kind, fields):
                    record(kind, tick+" "+instance, pins, result)
        for kind, pins, result in directed():
            record(kind, "- directed", pins, result)
    for key, count in EXPECTED.items():
        if size[key] != count:
            raise ValueError(f"{key} samples {size[key]} vs {count}")
    return size


if __name__ == "__main__":
    print(export())
