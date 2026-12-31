"""Coverage by history enumeration. The independent oracle counts consecutive votes."""
from itertools import product
from pathlib import Path

from experiments.legacy_release import ROOT as V1

HERE = Path(__file__).resolve().parent
SOURCE = V1 / "examples/stage62history"
FORMS = ("explicit", "packed", "generated")
DEPTHS = range(2, 6)


def trials(n):
    # No sample or reset at the first falling edge. Then reset even while stalled.
    yield 1, 0, 0
    yield 0, 0, 1
    for held in range(2):
        for history in product(range(2), repeat=n - 1):
            for control in product(range(2), repeat=3):
                for drain in range(2):
                    # N identical samples first establish held, regardless of prior history.
                    for value in (held,) * n + history:
                        yield 1, 1, value
                    yield control
                    for _ in range(n - 1):
                        yield 1, 1, drain


def events(n):
    for reset_n, sample, raw in trials(n):
        # Stable setup before each falling edge, disturbances at both other phases.
        yield 1, reset_n, sample, raw
        yield 0, reset_n, sample, raw
        yield 0, 1-reset_n, 1-sample, 1-raw
        yield 1, 1-reset_n, 1-sample, 1-raw


def oracle(n, pins):
    previous_clock = None
    held = candidate = None
    count = 0
    for clk, reset_n, sample, raw in pins:
        if previous_clock == 1 and not clk:
            if not reset_n:
                held, candidate, count = 0, None, 0
            elif sample:
                count = count + 1 if candidate == raw else 1
                candidate = raw
                if count >= n:
                    held = candidate
        previous_clock = clk
        yield "x" if held is None else str(held)
