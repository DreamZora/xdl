"""Hidden field and lane model. No generated Xumi or simulation result is an input."""
from itertools import product


def routes():
    empty = (0, 0, 0)
    rows = [empty, empty]

    def read():
        (va, a, sa), (vb, b, sb) = rows
        packed = sum((v * 32 + g * 8 + s % 8) * 64**i
                     for i, (v, g, s) in enumerate(rows))
        return dict(a=a, b=b, a_neg=int(sa < 0), b_neg=int(sb < 0),
                    a_seen=va, b_seen=vb, words=packed)

    initial = dict(rst=1, pause=0, clear=0, drop=0, load=1, idx=1, raw=63)
    yield dict(inputs=initial, expect=read())
    for seen, gate, skew in product(range(2), range(4), range(-4, 4)):
        word = 32 * seen + 8 * gate + skew % 8
        for idx, pause, drop, load, clear, rst in (
            (1,0,0,1,0,0), (0,0,0,1,0,0), (1,1,0,1,0,0), (0,1,1,0,0,0),
            (0,0,1,1,0,0), (0,0,0,1,0,0), (1,0,0,0,0,0), (0,0,0,1,1,0),
            (0,0,0,1,0,0), (1,0,0,1,0,1),
        ):
            pins = dict(rst=rst, pause=pause, clear=clear, drop=drop, load=load,
                        idx=idx, raw=63-word if pause or not load else word)
            prior = read()
            if rst or clear:
                rows[:] = empty, empty
            elif drop:
                rows[idx] = empty
            elif load and not pause:
                rows[idx] = (seen, gate, skew)
            yield dict(inputs=pins, before=prior, expect=read())


def cues():
    a = b = 0

    def read():
        return dict(enabled=a // 64, length=a // 8 % 8,
                    loud=int(0 < a % 8 < 4), backup=b)

    yield dict(inputs=dict(rst=1, erase=0, freeze=1, left=1, right=1, word_in=77),
               expect=read())
    for value in range(128):
        for erase, freeze, left, right, rst in (
            (0,0,0,1,0), (0,0,1,0,0), (0,1,1,1,0), (0,0,0,0,0),
            (0,0,1,1,0), (1,1,1,1,0), (0,0,1,1,0), (0,0,1,1,1)
        ):
            word = (127-value if freeze or not (left or right) else value)
            before = read()
            if rst or erase:
                a = b = 0
            elif not freeze:
                if left:
                    a = word
                if right:
                    b = word
            yield dict(inputs=dict(rst=rst, erase=erase, freeze=freeze,
                                   left=left, right=right, word_in=word),
                       before=before, expect=read())


# Force a different nominal type, truncated raw input, cross-lane update,
# a new value while paused, and missing reset of a single slot.
FAULTS = {
    "nominal": ("unpack(Route,raw)", "unpack(Copy,raw)", "E_TYPE"),
    "width": ("unpack(Route,raw)", "unpack(Route,slice(raw,4,0))", "E_TYPE"),
    "lane": ("saved,idx,value", "saved,idx ^ 1,value", "E_MISMATCH"),
    "pause": ("load & !pause", "load", "E_MISMATCH"),
    "drop": ("drop ? Route.zero", "drop ? incoming", "E_MISMATCH"),
}


def badges():
    slot = 0

    def read():
        return dict(active=slot // 16, tier=slot // 4 % 4,
                    late=int(slot % 4 >= 2), raw=slot)

    yield dict(inputs=dict(rst=1, cancel=0, lock=0, claim=1, word_in=31),
               expect=read())
    for value, bits in product(range(32), product(range(2), repeat=4)):
        for rst, cancel, lock, claim, word in ((0, 0, 0, 1, 31-value), (*bits, value)):
            before = read()
            if rst or cancel:
                slot = 0
            elif claim and not lock:
                slot = word
            yield dict(inputs=dict(rst=rst, cancel=cancel, lock=lock, claim=claim, word_in=word),
                       before=before, expect=read())
