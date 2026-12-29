"""Pin-level reference for the event log. Cycle numbers start at one."""

from ..stage36a.oracle import image


def _pins(index=0, *, read=1, write=None, data=0, freeze=0, rst=0):
    return dict(rst=rst, refresh=read, index=index, offer=int(write is not None),
                slot=write if write is not None else 0, sample=data, freeze=freeze)


def _trace():
    yield _pins(0, write=0, data=0xdead, rst=1)
    for i in range(256):
        yield _pins(i)
    yield _pins(read=0)

    # Write alone, read alone, freeze with a pending publication and a
    # conflicting write, then verify the blocked access by reading both rows.
    yield _pins(39, read=0, write=83, data=0x1234)
    yield _pins(83)
    yield _pins(39, write=83, data=0x4321, freeze=1)
    yield _pins(39, freeze=1)
    yield _pins(39)
    yield _pins(83)
    yield _pins(83, write=83, data=0xffff)
    yield _pins(83, write=83, data=0x8000)
    yield _pins(83, read=0, write=83, data=0, freeze=1)
    yield _pins(83)
    yield _pins(0, read=0)
    yield _pins(255, read=0, freeze=1)

    # Sweep every collision address, then read each new word while writing
    # the preceding slot. The last slot is checked before it is overwritten.
    for i in range(256):
        yield _pins(i, write=i, data=0xffff ^ (i * 257))
    yield _pins(255)
    for i in range(256):
        yield _pins(i, write=(i - 1) % 256, data=1 << (i % 16))

    # Reset on the very next edge and attempt to clobber the last write.
    yield _pins(254, write=254, data=0x6a5c, rst=1)
    yield _pins(0, write=0, data=0xffff, rst=1, freeze=1)
    yield _pins(254)
    yield _pins(155, write=254, data=0x5555, rst=1, freeze=1)
    for i in range(256):
        yield _pins((i * 73 + 109) % 256)
    yield _pins(read=0)
    yield _pins(read=0)


def _run(flip=False, fault=None):
    memory = image(flip)
    previous = None
    for pins in _trace():
        if pins["rst"]:
            current = published = 0
        else:
            old = previous["current"]
            published = old ^ (old >> 1)
            current = old
            if pins["freeze"]:
                if fault == "freeze_publication":
                    published = previous["published"]
            else:
                index = pins["index"]
                if pins["refresh"]:
                    current = memory[index]
                if pins["offer"] and fault != "drop_write":
                    memory[pins["slot"]] = pins["sample"]
                    if fault == "forward" and pins["refresh"]:
                        current = memory[index]
        result = dict(current=current, published=published)
        row = dict(inputs=pins, expect=result)
        if previous is not None:
            row["before"] = previous.copy()
        yield row
        previous = result


def rows(flip=False):
    return list(_run(flip))


def counts(rows):
    """Read, write and collision counts only include enabled accesses."""
    totals = dict(cycles=0, reads=0, writes=0, collisions=0, freezes=0, resets=0)
    for row in rows:
        pins = row["inputs"]
        totals["cycles"] += 1
        totals["freezes"] += pins["freeze"]
        totals["resets"] += pins["rst"]
        if pins["rst"] or pins["freeze"]:
            continue
        totals["reads"] += pins["refresh"]
        totals["writes"] += pins["offer"]
        if pins["refresh"] and pins["offer"] and pins["index"] == pins["slot"]:
            totals["collisions"] += 1
    return totals


def selfcheck():
    expected = rows()
    differences = {}
    for fault in ("drop_write", "forward", "freeze_publication"):
        for cycle, (good, bad) in enumerate(zip(expected, _run(fault=fault), strict=True), 1):
            if good["expect"] != bad["expect"]:
                differences[fault] = dict(cycle=cycle, inputs=good["inputs"],
                                          expected=good["expect"], actual=bad["expect"])
                break
        else:
            raise AssertionError(f"no witness for {fault}")
    return differences
