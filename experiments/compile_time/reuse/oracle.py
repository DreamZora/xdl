"""Count enabled edges and search positive multiples independently of the XUMI."""

import json


def _limit(target, quantum, strict):
    candidate = quantum
    while candidate < target or (strict and candidate == target):
        candidate += quantum
    return candidate


def vectors(t, a, q, strict_timer=False, strict_address=False):
    periods = (_limit(t, q, False), _limit(t, q, True))
    period = periods[strict_timer]
    capacity = _limit(a, q, strict_address)
    elapsed = pulse = 0
    rows = []

    def sample(rst, advance, request, addr):
        nonlocal elapsed, pulse
        inputs = dict(rst=rst, advance=advance, request=request, addr=addr)
        decode = dict(permit=int(request and addr < capacity),
                      final_word=int(request and addr == capacity - 1))
        before = dict(phase=elapsed % period, pulse=pulse, **decode)
        elapsed = 0 if rst else elapsed + advance
        pulse = int(not rst and advance and elapsed % period == 0)
        after = dict(phase=elapsed % period, pulse=pulse, **decode)
        row = dict(inputs=inputs, expect=after)
        if rows:
            row["before"] = before
        rows.append(row)

    # All policies see identical stimuli. Stall just after each possible pulse.
    addresses = range(1 << (a + q).bit_length())
    sample(1, 1, 1, 0)
    for addr in addresses:
        sample(0, 1, 1, addr)
        if addr + 1 in periods:
            sample(0, 0, 0, addr)

    sample(1, 1, 1, 0)
    for addr in addresses:
        sample(0, addr % 2, 0, addr)

    # Hold a terminal phase, then reset on the edge that would emit a pulse.
    for interval in sorted(set(periods)):
        sample(1, 0, 0, 0)
        for _ in range(interval - 1):
            sample(0, 1, 0, 0)
        sample(0, 0, 1, a - 1)
        sample(1, 1, 1, a - 1)
    return rows


def mismatches(actual, expected):
    """Count each differing sample once, in edge and output declaration order."""
    count = 0
    first = None
    for sample, (got, want) in enumerate(zip(actual, expected, strict=True), 1):
        changed = False
        for key, phase in (("before", "before"), ("expect", "after")):
            if sample == 1 and key == "before":
                continue
            for signal in ("phase", "pulse", "permit", "final_word"):
                if got[key][signal] != want[key][signal]:
                    changed = True
                    if first is None:
                        first = dict(sample=sample, phase=phase, signal=signal,
                                     expected=want[key][signal], actual=got[key][signal])
        count += changed
    return dict(count=count, first=first)


if __name__ == "__main__":
    for row in vectors(8, 12, 4)[:32]:
        print(json.dumps(row, separators=(",", ":")))
