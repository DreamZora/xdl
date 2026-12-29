"""Two independent transaction ledgers, with held producer pins during stalls."""
from collections import Counter, deque
from random import Random

from experiments.rtl_map.audit import require
from experiments.stage13.cases import Case


def leaf(a, b=None):
    pair = b is not None
    b = b if pair else a
    inputs = dict(clk=1, rst=1, valid_a=1, data_a=a, valid_b=1, data_b=b, ready_out=1)
    outputs = dict(ready_a=1, ready_b=1, valid_out=1, data_out=a+b if pair else a)
    if not pair:
        outputs["source_b"] = 1
    # First B alone blocks, A arrives. Then force replacements, partial and full
    # cancellation. Bit 0 is A, bit 1 is B, bit 2 is downstream ready, bit 3 reset.
    schedule = [8, 2, 3, 7, 7, 7, 0, 8, 1, 8, 3, 8, 3, 2, 6, 7, 0]
    rng = Random(117)
    schedule += [rng.randrange(8) | (8 if i in (90, 166) else 0) for i in range(256)]
    schedule += [15] + [7] * 16 + [4] * 3
    history, counts = [], Counter()
    order = deque(("a", "b"))
    offered, pending = {}, {}

    def outputs_at_pins():
        if pair:
            each = len(pending) == 2
            result = pending["a"] * (1 << b) + pending["b"] if each else 0
            replies = {k: int(k not in pending or (each and ready)) for k in order}
        else:
            winner = next((k for k in order if k in offered), None)
            each = winner is not None
            result = offered.get(winner, 0)
            replies = {k: int(ready and (not each or k == winner)) for k in order}
        pins = dict(ready_a=replies["a"], ready_b=replies["b"], valid_out=int(each), data_out=result)
        if not pair:
            pins["source_b"] = int(winner == "b")
        return pins

    for step, command in enumerate(schedule):
        reset, ready = (command >> 3) & 1, (command >> 2) & 1
        pins = dict(rst=reset, ready_out=ready)
        for i, (k, width) in enumerate((("a", a), ("b", b))):
            value = (step * 3 + i) % (1 << width) if step < 17 else rng.getrandbits(width)
            if command & (1 << i):
                offered.setdefault(k, value)
            pins["valid_" + k] = int(k in offered)
            pins["data_" + k] = offered.get(k, value)

        before = outputs_at_pins()
        accepted = []
        if reset:
            counts["cancelled_inputs"] += len(pending)
            pending.clear()
            order = deque(("a", "b"))
            accepted.extend(offered)
        else:
            delivered = before["valid_out"] and ready
            if delivered:
                counts["out"] += 1
                pending.clear()
            if before["valid_out"] and not ready:
                counts["blocked"] += 1
            if not pair and offered:
                chosen = next(k for k in order if k in offered)
                order.remove(chosen)
                if ready:
                    order.append(chosen)
                else:
                    order.appendleft(chosen)
            for k, value in offered.items():
                if before["ready_" + k]:
                    accepted.append(k)
                    counts[k] += 1
                    if pair:
                        pending[k] = value
            if pair and delivered:
                counts[f"replaced_{len(accepted)}"] += 1
            if not pair and len(offered) == 2:
                if step in range(len(schedule) - 19, len(schedule) - 3):
                    require(accepted == ["ab"[(step - (len(schedule) - 19)) % 2]], "unfair merge")
                counts["contended"] += 1
        history.append((pins, outputs_at_pins(), before))
        for k in accepted:
            del offered[k]
    require(not offered and not pending, "final drain")
    require(counts["blocked"] and counts["a"] and counts["b"], counts)
    require(counts["a"] + counts["b"] == counts["out"] * (2 if pair else 1) + counts["cancelled_inputs"],
            counts)
    if pair:
        require(all(counts[f"replaced_{n}"] for n in range(3)) and counts["cancelled_inputs"], counts)
    return (Case("pair_words" if pair else "alternate", dict(A=a, B=b) if pair else dict(W=a),
                 inputs, outputs, history), dict(counts))
