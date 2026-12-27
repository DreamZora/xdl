"""Reference cases without elaboration, simulation or generated hardware."""

from collections import deque
from itertools import product
from pathlib import Path
from random import Random

from ..stage13.cases import Case, signed
from ..stage6b.cases import CASES

LIB = Path("stdlib/std")
EXAMPLES = Path("examples/std")
REF = Path("experiments/stage22/ref")
GROUPS = {
    "bits": ("XMaskMerge", "XFirstOne"), "numeric": ("XExtend", "XNarrow", "XRoundEven"),
    "flow": ("XStored", "XCutReady"), "storage": ("XFifo",),
    "arb": ("XRoundRobin",), "cdc": ("XLevelSync",),
}
NEW = {"XRoundEven", "XFirstOne", "XCutReady"}
IMPORTS = {"MaskedPick": ["bits"], "Quantize": ["numeric"], "GrantPair": ["arb", "flow"],
           "StoredFifo": ["flow", "storage"], "LevelMonitor": ["cdc"]}
FAULTS = {
    "MaskedPick": (LIB / "XFirstOne.xdl", "req ^ rest", "req", (1, "after", "selected", 1, 3)),
    "Quantize": (LIB / "XRoundEven.xdl", "guard & (sticky | bit_at(whole, 0))", "guard",
                 (1, "after", "rounded", 0, 1)),
    "GrantPair": (LIB / "XCutReady.xdl", "let ready = !full", "let ready = !full | ready_out",
                  (4, "before", "ready_in", 0, 1)),
    "StoredFifo": (EXAMPLES / "StoredFifo.xdl", "ready_out = queue.ready_in", "ready_out = ready_out",
                   (2, "after", "ready_in", 1, 0)),
    "LevelMonitor": (EXAMPLES / "LevelMonitor.xdl", "data_in = data_in", "data_in = !data_in",
                     (6, "event", "held_out", 1, 0)),
}


def pick(w):
    full = (1 << w) - 1
    inputs = [(0, full, 3 & full), (1, full, 0), (full, 0, full), (0, full, full ^ (full >> 1))]
    if w <= 3:
        inputs.extend(product(range(1 << w), repeat=3))
    else:
        rng = Random(2201)
        inputs.extend(tuple(rng.getrandbits(w) for _ in range(3)) for _ in range(256))
    rows = []
    for old, new, mask in inputs:
        active = []
        for i in range(w):
            flag = 1 << i
            if (new if mask & flag else old) & flag:
                active.append(flag)
        rows.append((dict(prior=old, replacement=new, mask=mask),
                     dict(selected=active[0] if active else 0, valid=int(bool(active)),
                          multiple=int(len(active) > 1), changed=int(sum(active) != old))))
    return Case("MaskedPick", dict(W=w), dict(prior=w, replacement=w, mask=w),
                dict(selected=w, valid=1, multiple=1, changed=1), rows)


def quantize(w, f, n):
    r = w - f + 1
    unit, bound = 1 << f, 1 << (n-1)
    # Use magnitudes and integer division, independent of the signed floor circuit.
    inputs = [unit//2, -unit//2, 3*unit//2, -3*unit//2, (1 << (w-1))-1, -(1 << (w-1))]
    if w <= 10:
        inputs.extend(range(1 << w))
    else:
        for level in (-bound-1, -bound, -1, 0, bound-1, bound):
            inputs.extend(level*unit + unit//2 + offset for offset in (-1, 0, 1))
        rng = Random(2202)
        inputs.extend(rng.getrandbits(w) for _ in range(256))
    rows = []
    for value in inputs:
        bits = value % (1 << w)
        x = signed(bits, w)
        q, rem = divmod(abs(x), unit)
        if 2*rem > unit or (2*rem == unit and q % 2):
            q += 1
        if x < 0:
            q = -q
        limited = max(-bound, min(bound-1, q))
        rows.append((dict(data_in=bits), dict(rounded=q % (1 << r), data_out=limited % (1 << n),
                     residue=(q-limited) % (1 << r), inexact=int(rem != 0), clipped=int(q != limited))))
    return Case("Quantize", dict(W=w, F=f, N=n), dict(data_in=w),
                dict(rounded=r, data_out=n, residue=r, inexact=1, clipped=1), rows)


def grant(w):
    rng = Random(2203)
    pending = {}
    order = ["a", "b"]
    queued = deque()
    stimuli = [(1, "", 0), (0, "ab", 0), (0, "ab", 0), (0, "ab", 1), (0, "", 1),
               (0, "", 1), (0, "", 1), (0, "a", 0), (1, "ab", 1)]
    stimuli.extend((int(i in (97, 182)), rng.choice(("a", "b", "ab", "")), rng.randrange(2))
                   for i in range(256))
    stimuli.extend([(0, "", 1)] * 5)
    rows = []
    for reset, sources, ready in stimuli:
        for s in sources:
            pending.setdefault(s, rng.getrandbits(w))
        pins = dict(rst=reset, valid_a=int("a" in pending), valid_b=int("b" in pending),
                    data_a=pending.get("a", 0), data_b=pending.get("b", 0), ready_out=ready)

        def winner():
            return next((s for s in order if s in pending), "a")

        def view():
            space = int(len(queued) < 2)
            source, data = queued[0] if queued else ("a", 0)
            return dict(ready_in=space, take_a=space * int(winner() == "a"),
                        take_b=space * int(winner() == "b"), valid_out=int(bool(queued)),
                        source_b=int(source == "b"), data_out=data)

        before = view()
        accepted = None
        if reset:
            queued.clear()
            order[:] = ["a", "b"]
        else:
            if queued and ready:
                queued.popleft()
            if pending:
                source = winner()
                order.remove(source)
                order.insert(before["ready_in"], source)
                if before["ready_in"]:
                    accepted = source
                    queued.append((source, pending[source]))
        rows.append((pins, view(), before))
        if reset:
            pending.clear()
        elif accepted is not None:
            del pending[accepted]
    if queued or pending:
        raise ValueError("grant stream did not drain")
    return Case("GrantPair", dict(W=w), dict(clk=1, rst=1, valid_a=1, data_a=w, valid_b=1,
                data_b=w, ready_out=1), dict(ready_in=1, take_a=1, take_b=1, valid_out=1,
                source_b=1, data_out=w), rows, 2*w+5)


def stored(w, d):
    rng = Random(2204)
    stimuli = [(1, 0, 0)] + [(0, 1, 0)] * (d+5) + [(0, 1, 1)] * (4*d+3) + [(1, 1, 1)]
    stimuli.extend((int(i in (93, 107)), rng.randrange(2), rng.randrange(2)) for i in range(256))
    stimuli.extend([(0, 0, 1)] * (d+4))
    items = deque()
    offered = None
    rows = []
    for index, (reset, offer, ready) in enumerate(stimuli):
        if offered is None and offer:
            offered = rng.getrandbits(w)
        pins = dict(rst=reset, valid_in=int(offered is not None), data_in=offered or 0, ready_out=ready)

        def view(edge):
            # A word spends at least one cycle in the first stage. When full, the
            # youngest must still be in the first stage even after a long stall.
            staged = int(bool(items) and (len(items) > d or items[-1][0] == edge - 1))
            used = len(items) - staged
            return dict(ready_in=int(len(items) <= d or ready), valid_out=int(used > 0),
                        data_out=items[0][1] if used else 0, staged=staged, fifo_used=used)

        before = view(index)
        if reset:
            items.clear()
            offered = None
        else:
            if before["valid_out"] and ready:
                items.popleft()
            if offered is not None and before["ready_in"]:
                items.append((index, offered))
                offered = None
        rows.append((pins, view(index+1), before))
    if items or offered is not None:
        raise ValueError("buffered FIFO did not drain")
    bits = (d+1)*w + 1 + d.bit_length() + 2*max(1, (d-1).bit_length())
    return Case("StoredFifo", dict(W=w, D=d), dict(clk=1, rst=1, valid_in=1, data_in=w, ready_out=1),
                dict(ready_in=1, valid_out=1, data_out=w, staged=1, fifo_used=d.bit_length()), rows, bits)


def defaults():
    level = next(c for c in CASES if c.name == "level")
    return [pick(8), quantize(10, 3, 5), grant(8), stored(8, 3),
            Case("LevelMonitor", {}, dict.fromkeys(level.inputs, 1), dict.fromkeys(level.outputs, 1),
                 list(level.events), 5)]


def plans():
    for case in defaults():
        yield case, "group"
        yield case, "fault"
        if case.name in ("MaskedPick", "Quantize", "GrantPair"):
            yield case, "explicit"
    for case in (pick(1), pick(3), pick(65), quantize(4, 1, 2), quantize(17, 7, 8),
                 quantize(65, 17, 33), grant(1), grant(17), stored(1, 1), stored(17, 5)):
        yield case, "group"
