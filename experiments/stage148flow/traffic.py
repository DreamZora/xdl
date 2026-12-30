"""Build finished output groups at acceptance, not by modelling capacity registers."""
from collections import Counter, deque
from random import Random
from types import SimpleNamespace

from experiments.rtl_map.audit import require


def exercise(top, A, B, W=9):
    signed = top == "samples"
    inputs = dict(clk=1, rst=1, src_data=A*W, src_keep=A, src_last=1, src_valid=1, dst_ready=1)
    outputs = dict(src_ready=1, dst_data=B*W, dst_keep=B, dst_last=1, dst_valid=1)
    if signed:
        outputs["negatives"] = 16
    design = SimpleNamespace(top=top, name=top, inputs=inputs, outputs=outputs)
    stats = Counter()
    complete, pending = deque(), []
    total = 0
    rows = []

    def observe(ready):
        if complete:
            values, last = complete[0]
        else:
            values, last = [], False
        head = sum(word << (i*W) for i, word in enumerate(values))
        pins = dict(src_ready=int(len(complete) <= ready), dst_valid=int(bool(complete)),
                    dst_data=head, dst_keep=(1 << len(values))-1, dst_last=int(last))
        return dict(pins, negatives=total) if signed else pins

    def tick(ready, offer=None, reset=False):
        nonlocal total
        pins = dict(rst=int(reset), src_valid=int(offer is not None), dst_ready=int(ready))
        data, keep, last = offer or ((1 << (A*W))-1, (1 << A)-1, 1)
        pins.update(src_data=data, src_keep=keep, src_last=last)
        before = observe(ready)
        sent = not reset and offer is not None and before["src_ready"]
        if reset:
            stats["cancelled"] += len(pending) + sum(len(g) for g, _ in complete)
            stats["cancelled_tails"] += sum(last for _, last in complete)
            complete.clear()
            pending.clear()
            total = 0
        elif complete and ready:
            group, end = complete.popleft()
            stats["delivered"] += len(group)
            stats["tails"] += end
            stats["short"] += int(end and 0 < len(group) < B)
            stats["empty"] += int(end and not group)
            stats["replace"] += int(bool(sent))
            if signed:
                total = (total + sum(v >> (W-1) for v in group)) % 65536
        elif complete:
            stats["blocked"] += 1
        if sent:
            stats["beats"] += 1
            stats["accepted"] += keep.bit_count()
            stats["ends"] += last
            stats["skipped"] += int(not keep and not last)
            stats["holes"] += int(bool((keep+1) & keep))
            pending.extend((data >> (i*W)) & ((1 << W)-1) for i in range(A) if keep & (1 << i))
            if last:
                while len(pending) > B:
                    complete.append((pending[:B], False))
                    del pending[:B]
                complete.append((pending[:], True))
                pending.clear()
            else:
                while len(pending) >= B:
                    complete.append((pending[:B], False))
                    del pending[:B]
        row = dict(inputs=pins, expect=observe(ready))
        if rows:
            row['before'] = before
        rows.append(row)
        return sent

    # Reset while advertising junk. The new frame starts only on the next edge.
    tick(True, (1, 1, 1), True)
    tick(False, (0, 0, 1))
    tick(False, (0, 1, 1))
    tick(True, (0, 1, 1))
    tick(True, (0, 0, 0))
    tick(True, (0, 0, 1))
    tick(True, (0, 1, 0))
    tick(False, reset=True)
    full = (1 << A) - 1
    tick(False, ((1 << (A*W))-1, full, 1))
    tick(False)
    tick(False, reset=True)
    rng = Random(148)
    offer = None
    for step in range(230):
        if step in (60, 139):
            tick(False, offer, True)
            offer = None
            continue
        if offer is None and rng.randrange(7):
            # Repeated values distinguish payload from presence and boundary marker.
            if signed:
                values = [rng.choice([-1, -(1 << (W-1)), 0, rng.getrandbits(W)]) for _ in range(A)]
                values = [value % (1 << W) for value in values]
            else:
                values = [(rng.getrandbits(1) << 8) | rng.choice([0, 2, 2, 255]) for _ in range(A)]
            data = sum(value << (i*W) for i, value in enumerate(values))
            offer = (data, rng.choice([full, 0, rng.getrandbits(A)]), int(not rng.randrange(4)))
        if tick(bool(rng.randrange(3)), offer):
            offer = None
    # Finish any stalled beat and explicitly close any residual partial group.
    for target in (offer, (0, 0, 1)):
        if target is not None:
            while not tick(True, target):
                require(len(rows) < 400, "drain failed")
    while complete:
        tick(True)
    require(not pending and stats["accepted"] == stats["delivered"] + stats["cancelled"], stats)
    require(stats["ends"] == stats["tails"] + stats["cancelled_tails"], stats)
    require(all(stats[k] for k in ("replace", "blocked", "empty", "skipped", "cancelled")), stats)
    require((B == 1 or stats["short"]) and (A == 1 or stats["holes"]), stats)
    return design, rows, stats
