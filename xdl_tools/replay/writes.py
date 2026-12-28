"""Compare accepted and observed single-port writes on an explicit edge calendar.

Each entry is (one-based event, address, data), in ascending event order. Edges
include resets. Acceptance, cancellation and masking belong to the caller's
contract. All supplied writes must reach this port after the selected number
of active edges. This checker never infers latency from the observed device.
"""
from ..coverage import require


def compare_writes(edges, accepted, observed, *, latency, depth, width):
    """Reject malformed or truncated traces and report the first wrong command."""
    for name, number, minimum in (("latency", latency, 0), ("depth", depth, 1), ("width", width, 1)):
        require(type(number) is int and number >= minimum, f"invalid {name}")
    events = list(edges)
    require(events and all(type(n) is int and n > 0 for n in events)
            and all(a < b for a, b in zip(events, events[1:])), "invalid edge calendar")
    index = {n: i for i, n in enumerate(events)}

    def schedule(rows, shift):
        previous = 0
        result = {}
        for row in rows:
            require(isinstance(row, (tuple, list)) and len(row) == 3
                    and all(type(x) is int for x in row), "invalid write entry")
            n, address, data = row
            require(n > previous and n in index, f"duplicate, unordered or inactive write event {n}")
            require(0 <= address < depth and data >= 0 and data.bit_length() <= width,
                    f"write outside port width or memory at event {n}")
            target = index[n] + shift
            require(target < len(events), f"missing observation edge for event {n}")
            result[events[target]] = (n, [address, data])
            previous = n
        return result

    pending = schedule(accepted, latency)
    actual = schedule(observed, 0)
    first = None
    count = 0
    for event in events:
        source, expected = pending.get(event, (None, None))
        _, got = actual.get(event, (None, None))
        if expected != got:
            count += 1
            if first is None:
                kind = "unexpected" if expected is None else "missing" if got is None else "mismatch"
                first = dict(kind=kind, event=event, accepted_at=source, expected=expected, observed=got)
    return dict(edges=len(events), accepted=len(pending), observed=len(actual), latency=latency,
                differences=count, first=first, status="failed" if count else "matched")
