"""Model pulse parity and counted windows by their input edge numbers."""
from collections import Counter


def stimulus(size):
    for i in range(size):
        # Align the first three falling edges with rising edges; the source
        # starts unknown and sees its first synchronous clear in row 2.
        a = i % 2
        b = (1 - a) if i < 18 else ((i + 1) // 3) % 2
        yield dict(a=0 if 21 <= i % 193 < 33 else a,
                   b=1 if 49 <= i % 193 < 66 else b,
                   clear=int(i <= 1 or i % 531 in (9, 10)),
                   reset_n=int(i >= 2 and i % 193 not in (51, 52)),
                   issue=int(i % 13 not in (7, 8, 10)), gate=int(i % 17 != 4))


def meter(size):
    prior, pulses, windows, active = None, None, [], 0
    totals, rows, probes = Counter(), [], []
    for pins in stimulus(size):
        rise = prior is not None and not prior['a'] and pins['a']
        fall = prior is not None and prior['b'] and not pins['b']
        totals['simultaneous'] += rise and fall
        totals['neither'] += not (rise or fall)

        # Window n receives the parity at window n-1. Gating for counting
        # uses the parity sampled at window n-2. Both observe PRE-rise data.
        if not pins['reset_n']:
            totals['async_without_edge'] += not fall
            windows, active = [], 0
        elif fall:
            if len(windows) < 2:
                windows.append(0)
                totals['release_edges'] += 1
            else:
                valid = windows[-2] and pins['gate']
                active += valid
                totals['valid_windows'] += valid
                totals['gated'] += not pins['gate']
                windows.append(pulses % 2)
        if rise:
            if pins['clear']:
                pulses = 0
            elif pins['issue']:
                pulses += 1
                totals['accepted'] += 1
            else:
                totals['paused'] += 1
        prior = pins
        out = dict(issued=None if pulses is None else pulses % 32,
                   tail=None if pulses is None else pulses % 4,
                   measured=active % 16,
                   parity=windows[-2] if len(windows) >= 2 else 0)
        rows.append(dict(inputs=pins, expect=out))
        probes.append({'meter.history': windows[-3] if len(windows) >= 3 else 0,
                       'meter.phase': None if pulses is None else pulses % 2})
    return rows, probes, totals
