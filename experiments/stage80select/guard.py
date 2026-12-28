"""Experiment only. Specialize a wrapper's valid output for a fixed lane count."""
from ..stage78lang import require
from . import addresses


def guard(n, index):
    # The empty suffix is equal. Extend the compared suffix by one higher bit.
    expr = "1"
    for bit in range(addresses(n)):
        op = "|" if (n-1) & (1 << bit) else "&"
        expr = f"(!bit_at({index}, {bit}) {op} {expr})"
    return expr


def replace_valid(source, case, cold=False):
    index = "index"
    if cold:
        index = "slice(pins, K - 1, 0)" if case.w else "(payload | (cold & mask))"
    text = source.read_text()
    require(text.count("drive valid = pick.valid") == 1, "missing valid assignment")
    return text.replace("drive valid = pick.valid", "drive valid = "+guard(case.n, index))
