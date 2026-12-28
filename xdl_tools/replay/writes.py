"""Compare accepted and observed single-port writes on an explicit edge calendar.

Entries use one-based event numbers. Edges include resets. The caller supplies
the acceptance and cancellation contract and normalizes the actual pin ordering
and polarity. This checker never infers latency from the observed device.
"""
from ..coverage import require


def _calendar(edges, latency, depth, width):
    for name, number, minimum in (("latency", latency, 0), ("depth", depth, 1), ("width", width, 1)):
        require(type(number) is int and number >= minimum, f"invalid {name}")
    events = list(edges)
    require(events and all(type(n) is int and n > 0 for n in events)
            and all(a < b for a, b in zip(events, events[1:])), "invalid edge calendar")
    return events, {n: i for i, n in enumerate(events)}


def compare_writes(edges, accepted, observed, *, latency, depth, width):
    """Compare ordered full-word (event, address, data) records."""
    events, index = _calendar(edges, latency, depth, width)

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


def compare_masked_writes(edges, accepted, observed, *, latency, depth, width, sampled_edges, merged=False):
    """Check (event, address, data, enable_bits) records on one logical port.

    Accepted rows have a unique edge and a one-based sequence number, including
    zero-mask requests. A physical update may be split across disjoint rows at
    the same edge. Enable bits are active high. Only enabled data bits matter.
    Reject incomplete probe calendars, even if no updates were due at the end.

    The specified latency is an exact count of active edges. For a mapping
    that coalesces multiple logical writes, the fixed-latency comparison is
    diagnostic only. Return incomplete with actual per-edge bit coverage.
    """
    events, index = _calendar(edges, latency, depth, width)
    require(type(merged) is bool, "invalid merge flag")
    samples = list(sampled_edges)
    require(all(type(n) is int for n in samples), "invalid observation calendar")
    if events != samples:
        offset = next((i for i, (a, b) in enumerate(zip(events, samples)) if a != b),
                      min(len(events), len(samples)))
        expected = events[offset] if offset < len(events) else None
        actual = samples[offset] if offset < len(samples) else None
        raise ValueError(f"observation calendar at sample {offset+1}: expected {expected}, got {actual}")

    def records(rows, split):
        previous = 0
        for row in rows:
            require(isinstance(row, (tuple, list)) and len(row) == 4
                    and all(type(x) is int for x in row), "invalid masked write entry")
            n, address, data, mask = row
            require(n in index and (n > previous or (split and n == previous)),
                    f"duplicate, unordered or inactive write event {n}")
            require(0 <= address < depth and min(data, mask) >= 0
                    and max(data, mask).bit_length() <= width,
                    f"write outside port width or memory at event {n}")
            yield n, address, data & mask, mask
            previous = n

    pending = {}
    requested = enabled = zero = 0
    for requested, (n, address, data, mask) in enumerate(records(accepted, False), 1):
        target = index[n] + latency
        if not mask:
            zero += 1
        if target >= len(events):
            require(not mask, f"missing observation edge for event {n}")
            continue
        enabled += mask.bit_count()
        pending[events[target]] = (requested, n, address, data, mask)

    grouped = {}
    bits = fragments = 0
    for n, address, data, mask in records(observed, True):
        if mask:
            grouped.setdefault(n, []).append([address, data, mask])
            bits += mask.bit_count()
            fragments += 1

    first = None
    count = 0
    for n in events:
        sequence, source, address, data, mask = pending.get(n, (None, None, None, 0, 0))
        rows = grouped.get(n, [])
        seen = duplicate = wrong_bits = wrong_address = 0
        for addr, value, valid in rows:
            if address is not None and addr != address:
                wrong_address |= valid
                continue
            duplicate |= valid & seen
            seen |= valid
            wrong_bits |= (value ^ data) & valid & mask
        missing, extra = mask & ~seen, seen & ~mask
        if not (wrong_address or duplicate or wrong_bits or missing or extra):
            continue
        count += 1
        if first is not None:
            continue
        if not mask:
            kind = "unexpected"
        elif not rows:
            kind = "missing"
        elif wrong_address:
            kind = "address"
        elif duplicate:
            kind = "duplicate"
        elif missing or extra:
            kind = "mask"
        else:
            kind = "data"
        first = dict(event=n, kind=kind, sequence=sequence, accepted_at=source,
                     expected=None if source is None else [address, data, mask], observed=rows,
                     missing=missing, extra=extra, duplicate=duplicate,
                     wrong_data=wrong_bits, wrong_address=wrong_address)

    result = dict(edges=len(events), accepted=requested, zero_masks=zero, latency=latency,
                  observed=len(grouped), fragments=fragments, enabled_bits=enabled, observed_bits=bits,
                  differences=count, first=first, status="failed" if count else "matched")
    if merged:
        result.update(status="incomplete", reason="merged_updates", sampled=[events[0], events[-1]],
                      coverage=[[n, addr, mask] for n, rows in grouped.items() for addr, _, mask in rows])
    return result
