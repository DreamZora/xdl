"""The small cases exercise full periods. Also check default and wide startup."""

HALF_PERIODS = (1, 2, 3, 5, 8, 9, 25_000_000, 2**32 + 3)


def parameters(n):
    if n == 25_000_000:
        return {}
    return {"CLK_HZ": 6 * n, "BLINK_HZ": 3}


def trace(n):
    if n <= 9:
        # Reset at the would-be fifth toggle, and again while the LED is on.
        resets = [1] * 3 + [0] * (5 * n - 1) + [1] * 2 + [0] * n + [1] + [0] * (4 * n)
    else:
        resets = [1, 1] + [0] * 32
    elapsed = 0
    for rst in resets:
        elapsed = 0 if rst else elapsed + 1
        yield {"rst": rst}, {"led": (elapsed // n) % 2}


def cases():
    for n in HALF_PERIODS:
        yield "blink", parameters(n), list(trace(n))
