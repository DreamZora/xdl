"""Pin- and cycle-level comparison of three ready/valid buffers."""

from itertools import product

# (library key, logical capacity, combinational bypass)
KINDS = {
    "XStored": ("flow", 1, False),
    "XSkid": ("queues", 1, True),
    "XCutReady": ("flow", 2, False),
}
RESET = (1, 0, 0, 0)


def workload(width, name):
    """Each prefix begins with reset. A sink samples the pre-edge pins."""
    if width == 8:
        # 1. Unblocked, 2. exchange, 3. blocked twice then drain.
        # Last B is another identical word if already accepted. A stalled
        # source holds B until the first handshake or a synchronous reset.
        a, b = 0xA5, 0x3C
        return [
            RESET, (0, 1, a, 1), (0, 0, 0, 1),
            RESET, (0, 1, a, 0), (0, 1, b, 1),
            RESET, (0, 1, a, 0), (0, 1, b, 0), (0, 1, b, 1),
            RESET,
        ]
    if width != 1:
        raise ValueError("only W=1 and W=8 are audited")
    prefixes = [[]]
    for depth in range(1, KINDS[name][1] + 1):
        for words in product(range(2), repeat=depth):
            prefixes.append([(0, 1, word, 0) for word in words])
    if name == "XStored":
        # Empty but holding stale 1, distinguishable even when invalid.
        prefixes.append([(0, 1, 1, 0), (0, 0, 0, 1)])
    return [edge for prefix in prefixes for drive in product(range(2), repeat=4)
            for edge in (RESET, *prefix, drive)]


def reference(name, drives):
    """Logical queue with a last-value policy and a bypass when empty."""
    _, capacity, bypass = KINDS[name]
    keep = name == "XStored"
    pending, last = [], 0

    def pins():
        ready = len(pending) < capacity or (keep and sink)
        offered = pending or ([word] if bypass and valid else [])
        data = offered[0] if offered else (last if keep else 0)
        return dict(ready_in=int(ready), valid_out=int(bool(offered)), data_out=data)

    rows = []
    for rst, valid, word, sink in drives:
        before = pins() if rows else None
        if rst:
            pending, last = [], 0
        else:
            if before["ready_in"] and valid:
                pending.append(word)
                last = word
            if before["valid_out"] and sink:
                pending.pop(0)
        assert len(pending) <= capacity
        row = dict(inputs=dict(rst=rst, valid_in=valid, data_in=word, ready_out=sink),
                   expect=pins())
        if before is not None:
            row["before"] = before
        rows.append(row)
    return rows


def witness(rows):
    """1-based edges on which requests and transfers actually occur."""
    accepted, delivered = [], []
    for i, row in enumerate(rows, 1):
        src = row["inputs"]
        if src["rst"]:
            continue
        before = row["before"]
        if before["ready_in"] and src["valid_in"]:
            accepted.append(i)
        if before["valid_out"] and src["ready_out"]:
            delivered.append([i, before["data_out"]])
    return dict(accepted=accepted, delivered=delivered, idle=rows[2]["expect"]["data_out"])
