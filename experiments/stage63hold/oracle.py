"""Pin-level events and independent sampling of a latched alarm on another clock."""
from itertools import product


def trace():
    # (sense edge, display edge, active low clear, blank, fault, erase)
    samples = [(1, 1, 0, 1, 0, 0), (1, 1, 1, 0, 1, 1), (0, 1, 1, 0, 0, 0),
               (1, 1, 1, 0, 0, 1), (0, 1, 1, 1, 1, 0), (1, 0, 0, 0, 1, 0)]
    matrix = list(product(range(2), repeat=6))
    # Permutation cycles all combinations without sorting by clock activity.
    samples.extend(matrix[(i * 29 + j) % 64] for j in range(8) for i in range(64))
    latched, history = None, [None, None]
    for sense, display, clear_n, blank, fault, erase in samples:
        pins = dict(sense=0, display=0, clear_n=clear_n, blank=blank, fault=fault, erase=erase)
        yield pins, dict(latched=latched, alarm=history[0])
        if display:
            history = [0, 0] if blank else [history[1], latched]
        if sense:
            if not clear_n:
                latched = 0
            elif fault:
                latched = 1
            elif erase:
                latched = 0
        yield dict(pins, sense=sense, display=display), dict(latched=latched, alarm=history[0])
        yield pins, dict(latched=latched, alarm=history[0])
