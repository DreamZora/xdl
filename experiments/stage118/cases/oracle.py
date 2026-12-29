"""External contracts: sample deadlines, FIFO delivery and a stall interval."""
from itertools import product


def optics():
    def sample(value=None, **control):
        return dict(good=int(value is not None), code=value or 0, **(dict(rst=0, clear=0) | control))

    # First triplet distinguishes a one-cycle error even when valids align.
    yield sample(rst=1)
    for key in ("clear", "rst"):
        yield sample(3)
        yield sample(10)
        yield sample(23)
        yield sample(17, **{key: 1})
    for a, b in product(range(32), repeat=2):
        yield sample(a)
        yield sample(b)
        yield sample()
        yield sample()


def optical_reference(inputs):
    """Index by publication time, not by shift-register contents."""
    due = {}
    for n, pins in enumerate(inputs, 1):
        before = due.pop(n, None)
        if pins["rst"] or pins["clear"]:
            due.clear()
        elif pins["good"]:
            due[n + 2] = pins["code"]
        after = due.get(n + 1)
        yield (dict(pixel=before or 0, valid=int(before is not None)),
               dict(pixel=after or 0, valid=int(after is not None)))


def tickets():
    def sample(ticket=None, grant=0, **control):
        return dict(issue=int(ticket is not None), issue_id=ticket or 0, grant=grant,
                    **(dict(rst=0, clear=0) | control))

    yield sample(rst=1)
    yield sample(3)
    yield sample(9)
    for _ in range(3):
        yield sample(grant=1)

    # Include requests and a possible dequeue at cancellation.
    for key in ("clear", "rst"):
        yield sample(4)
        yield sample(7)
        yield sample(1, grant=1, **{key: 1})

    # Every distinct ordered pair is followed by a full-slot replacement.
    for a, b in product(range(16), repeat=2):
        if a == b:
            continue
        c = next(k for k in range(16) if k not in (a, b))
        yield sample(a)
        yield sample(b)
        yield sample(c, grant=1)
        yield sample(grant=1)
        yield sample()
        yield sample(grant=1)


def dispatch_reference(inputs):
    """Two slots specified as an ordered list. Only accepted tickets enter it."""
    waiting = []
    for pins in inputs:
        def visible():
            front = bool(waiting and not pins["clear"])
            retired = front and pins["grant"]
            space = len(waiting) < 2 or retired
            return dict(accepted=int(space and pins["issue"] and not pins["clear"]),
                        offered=int(front), retired=int(retired),
                        retire_id=waiting[0] if front else 0)

        before = visible()
        if pins["rst"] or pins["clear"]:
            waiting.clear()
        else:
            if before["retired"]:
                waiting.pop(0)
            if before["accepted"]:
                waiting.append(pins["issue_id"])
        yield before, visible()


def rows(inputs, reference):
    for n, (pins, (before, after)) in enumerate(zip(inputs, reference(inputs), strict=True)):
        item = dict(inputs=pins, expect=after)
        if n:
            item["before"] = before
        yield item
