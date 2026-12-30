"""Independent reference: index accepted samples, not hardware pipeline slots."""
from pathlib import Path
from random import Random

HERE = Path(__file__).resolve().parent
# W, delay, change coding. The final cases change a single parameter or return
# to a previous specialization, so a stale Boolean cache entry is observable.
BASE = [(5, 0, False), (5, 0, True), (5, 1, True), (5, 1, False),
        (1, 3, True), (65, 2, False), (5, 3, True)]
# Reference width, added delay, independent change coding.
EDITED = [(5, 0, False, 5, 0, False), (5, 0, False, 5, 0, True),
          (5, 0, False, 5, 1, True), (5, 0, False, 5, 1, False),
          (5, 0, True, 1, 0, False), (5, 1, True, 5, 0, True),
          (5, 3, False, 7, 2, True), (1, 0, True, 65, 2, False)]
PUBLIC = (EDITED[0], EDITED[-2])


def parameters(arm, w, n, delta, ref_w=None, offset=None, ref_delta=None):
    if arm == "typed":
        params = dict(W=w, N=n, DELTA=delta)
        if ref_w is not None:
            params.update(REF_W=ref_w, OFFSET=offset, REF_DELTA=ref_delta)
    else:
        params = dict(W=w, LAG_CODE=n+1, TYPE_CODE=int(delta)+1)
        if ref_w is not None:
            params.update(REF_W=ref_w, OFFSET_CODE=offset+1, REF_TYPE=int(ref_delta)+1)
    return params


def ports(w, n, delta, ref_w=None, offset=None, ref_delta=None):
    r = ref_w or w
    return dict(rst=1, clear=1, take=1, probe=w, cal=r), dict(raw=w, coded=w, reference=r)


def state(w, n, delta, ref_w=None, offset=None, ref_delta=None):
    reference = (ref_w, n + offset, ref_delta) if ref_w else (w, 1, False)
    regs = {}
    for name, (width, distance, diff) in (("primary", (w, n, delta)), ("monitor", reference)):
        for i in range(distance):
            regs[f"scope.{name}.slot$gen${i}.held"] = width
        if diff:
            regs[f"scope.{name}.prior.held"] = width
    return regs


def samples(w, n, delta, ref_w=None, offset=None, ref_delta=None, *, public=False):
    rng = Random(15808)
    ref_lag = n + offset if ref_w else 1
    history = []

    def at(channel, distance, live):
        if distance == 0:
            return live
        return history[-distance][channel] if len(history) >= distance else 0

    def observe():
        raw = at(0, n, probe)
        base = at(1, ref_lag, cal)
        coded = raw ^ at(0, n+1, probe) if delta else raw
        reference = base ^ at(1, ref_lag+1, cal) if ref_delta else base
        return dict(raw=raw, coded=coded, reference=reference)

    for i in range(10 if public else 193):
        probe = rng.getrandbits(w)
        cal = rng.getrandbits(ref_w or w)
        rst = int(i % 47 == 0)
        clear = int(i % 21 in (10, 18) or i == 47)
        take = int(i % 21 not in (7, 8, 10, 11, 17))
        row = dict(inputs=dict(rst=rst, clear=clear, take=take, probe=probe, cal=cal))
        if i:
            row["before"] = observe()
        if rst or clear:
            history.clear()
        elif take:
            history.append((probe, cal))
        yield dict(row, expect=observe())
