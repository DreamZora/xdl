"""Predict the N0 trace and all 16 PE taps from coordinates, not from RTL."""
from ..oracle import ZERO, pack, trace

INPUTS = dict(clk=1, rst_n=1, start=1, a_in=128, b_in=128)
OUTPUTS = dict(c_buf=512, done=1, dbg_fsm_state=3, dbg_weight=128, dbg_act=128,
               dbg_psum=512, dbg_west=32, dbg_south=128)
CLEAR = dict.fromkeys(OUTPUTS, 0)


def taps(t, a, b, previous):
    """Closed form after launch. No FSM, shift registers or neighbour simulation."""
    weights, activations, partial = [], [], []
    for r in range(4):
        for c in range(4):
            i = 4*r + c
            weights.append((b if t > c else previous)[i])
            # A[k,r] enters from the west on edge 5+k+r. At column c the
            # partial dot product has exactly r+1 terms from the same k.
            k = t - 5 - r - c
            if 0 <= k < 4:
                activations.append(a[4*k+r])
                partial.append(sum(a[4*k+j] * b[4*j+c] for j in range(r+1)))
            else:
                activations.append(0)
                partial.append(0)
    west = sum((a[4*(t-4-r)+r] & 255) << (8*r)
               for r in range(4) if 0 <= t-4-r < 4)
    sums = pack(tuple(partial), 32)
    return dict(dbg_fsm_state=1 if t < 4 else 2 if t < 11 else 3 if t < 14 else 0,
                dbg_weight=pack(tuple(weights), 8), dbg_act=pack(tuple(activations), 8),
                dbg_psum=sums, dbg_west=west, dbg_south=sums >> 384)


def vectors(samples=None):
    """Low then rising for each N0 sample. Preserve the three low reset checks."""
    before = CLEAR
    previous = a = b = ZERO
    for sample in (trace() if samples is None else samples):
        inputs = dict(rst_n=sample.rst_n, start=sample.start,
                      a_in=pack(sample.a, 8), b_in=pack(sample.b, 8))
        if not sample.rst_n:
            before = CLEAR
            a = b = ZERO
        if sample.start:
            previous, a, b = b, sample.a, sample.b
        yield dict(inputs=dict(clk=0, **inputs), expect=before.copy())
        state = taps(sample.cycle, a, b, previous) if sample.rst_n else CLEAR
        before = dict(state, c_buf=pack(sample.c, 32), done=sample.done)
        yield dict(inputs=dict(clk=1, **inputs), expect=before.copy())
