"""A set of live global handles and a per-handle dictionary of written bits."""
from itertools import product


def inputs():
    def p(**kw):
        return dict(rst=0, issue=0, retire=0, slot_a=0, slot_b=0, id_a=0, id_b=4,
                    tag_a=5, tag_b=10, mask_a=15, mask_b=15) | kw

    yield p(rst=1)
    yield p(issue=3, mask_a=5)
    yield p(issue=3, retire=3, tag_a=8, tag_b=7)
    yield p(retire=3, id_a=4, id_b=0)
    yield p(issue=3, slot_a=3, slot_b=3, retire=2, id_b=7)
    yield p(issue=3, slot_b=2, retire=3, id_a=3)
    yield p(rst=1, issue=3, retire=3, id_b=6)
    yield p(issue=3, mask_a=0, mask_b=0)
    yield p(retire=3)
    # Sweep every pair of local request slots and return IDs. A second
    # pass with sparse enables helps expose cross-lane coupling.
    for n, (a, b, x, y) in enumerate(product(range(4), range(4), range(8), range(8))):
        args = dict(slot_a=a, slot_b=b, id_a=x, id_b=y, tag_a=(n*13) % 16, tag_b=(n*7) % 16)
        yield p(issue=3, retire=3, **args)
        yield p(issue=(a+y) % 4, retire=(b+x) % 4,
                mask_a=(3, 12, 0, 15)[y % 4], mask_b=(0, 1, 8, 15)[x % 4], **args)
    for i in range(4):
        yield p(retire=3, id_a=i, id_b=i+4)
    yield p()


def rows():
    live = set()
    notes = {key: {} for key in range(7)}
    previous = None
    for pins in inputs():
        issued = freed = value = 0
        known = 255
        if pins["rst"]:
            live.clear()
        else:
            for name, valid, flag, offset in (("a", range(4), 1, 0), ("b", range(4, 7), 2, 4)):
                old = pins["id_" + name]
                if pins["retire"] & flag and old in valid and old in live:
                    freed += flag
                    live.remove(old)
                    for bit in range(4):
                        if bit in notes[old]:
                            value |= notes[old][bit] << (offset + bit)
                        else:
                            known &= ~(1 << (offset + bit))
                new = valid.start + pins["slot_" + name]
                if pins["issue"] & flag and new in valid and new not in live:
                    issued += flag
                    live.add(new)
                    for bit in range(4):
                        if pins["mask_" + name] & 1 << bit:
                            notes[new][bit] = (pins["tag_" + name] >> bit) & 1
        observed = dict(issued=dict(value=issued, known=3), freed=dict(value=freed, known=3),
                        held=dict(value=sum(1 << i for i in live), known=127),
                        tokens=dict(value=value, known=known))
        yield dict(inputs=pins, before=previous, after=observed)
        previous = observed
