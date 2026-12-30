"""Count from absolute issuance, track fees by receipt number rather than hardware slot."""
from collections import Counter, deque
from random import Random

from experiments.stage78lang.replay import require


def ports(depth, width, station=False, upgraded=False):
    bits = max(1, (depth - 1).bit_length())
    inputs = dict(clk=1, rst=1, lodge=1, reply=1, ticket=bits, amount=width)
    outputs = dict(room=1, issued=bits, rejected=1, valid=1, paid=width)
    if not station or upgraded:
        inputs["flagged"] = 1
        outputs["alert"] = 1
    inputs["pay"] = 1
    if station:
        inputs["paused"] = 1
    outputs["in_use"] = depth.bit_length()
    if not station:
        outputs.update(spare=depth.bit_length(), in_review=depth.bit_length(),
                       ready_reply=1, pay_tag=bits)
    return inputs, outputs


def generate(depth, width, *, station=False, upgraded=False, public=False):
    rng = Random((771 if station else 1503) + depth + 10 * width + public)
    issued = 0
    order = deque()
    waiting = {}
    replies = {}
    counts = Counter()
    frames = []

    def pins(p):
        head = replies.get(order[0]) if order else None
        valid = head is not None and not p.get("paused")
        room = len(order) < depth or (valid and p["pay"])
        outputs = dict(room=int(room), issued=issued % depth if p["lodge"] and room else 0,
                       rejected=int(p["reply"] and p["ticket"] not in waiting),
                       valid=int(valid), paid=head[0] if valid else 0, in_use=len(order))
        if not station or upgraded:
            outputs["alert"] = head[1] if valid else 0
        if not station:
            outputs.update(spare=depth-len(order), in_review=len(waiting),
                           ready_reply=int(p["ticket"] in waiting), pay_tag=order[0] % depth if valid else 0)
        return outputs

    def step(*, rst=0, lodge=0, ticket=None, amount=0, flagged=0, pay=0, paused=0):
        nonlocal issued
        p = dict(rst=rst, lodge=lodge, reply=int(ticket is not None),
                 ticket=ticket or 0, amount=amount, pay=pay)
        if not station or upgraded:
            p["flagged"] = flagged
        if station:
            p["paused"] = paused
        pre = pins(p)
        if rst:
            counts["cancelled"] += len(order)
            counts["cancelled_done"] += len(replies)
            issued = 0
            order.clear()
            replies.clear()
            waiting.clear()
        else:
            pop = pre["valid"] and pay
            push = pre["room"] and lodge
            if len(order) == depth and lodge:
                counts["replace" if pop else "blocked"] += 1
            if ticket is not None:
                if ticket in waiting:
                    seq = waiting.pop(ticket)
                    replies[seq] = (amount, flagged)
                    counts["returned"] += 1
                    counts["out_of_order"] += int(seq != order[0])
                    counts["returned_paused"] += int(paused)
                elif ticket >= depth:
                    counts["spare"] += 1
                elif any(seq % depth == ticket for seq in order):
                    counts["duplicate"] += 1
                else:
                    counts["unassigned"] += 1
            if pop:
                fee = replies.pop(order.popleft())
                require(fee[0] == pre["paid"], fee)
                counts["paid"] += 1
                counts["alerts"] += fee[1]
            if push:
                tag = issued % depth
                require(all(seq % depth != tag for seq in order), (tag, order))
                order.append(issued)
                waiting[tag] = issued
                issued += 1
                counts["lodged"] += 1

        require(counts["lodged"] - counts["paid"] - counts["cancelled"] == len(order)
                == len(waiting) + len(replies) <= depth, counts)
        frame = dict(inputs=p, expect=pins(p))
        if frames:
            frame["before"] = pre
        frames.append(frame)

    # Return in reverse order, keeping the desk closed. Equal amounts must
    # neither collapse two receipts nor pair a flag with the wrong amount.
    step(rst=1)
    step(ticket=0)
    for _ in range(depth):
        step(lodge=1)
    for t in reversed(range(depth)):
        step(ticket=t, amount=1, flagged=t % 2, paused=int(station), lodge=1)
    step(ticket=0, amount=0, flagged=1, lodge=1)
    step(ticket=0, lodge=1, pay=1)
    step(rst=1, lodge=1, pay=1)
    if depth & (depth - 1) or depth == 1:
        step(ticket=depth)
    for i in range(43 if public else 389):
        if i in (23, 174, 271):
            step(rst=1, ticket=0, lodge=1, pay=1)
            continue
        tag = None
        if waiting and rng.randrange(3):
            tag = rng.choice(tuple(waiting))
        elif rng.randrange(2):
            tag = rng.randrange(1 << max(1, (depth - 1).bit_length()))
        step(lodge=int(rng.randrange(4) != 0), ticket=tag, amount=rng.getrandbits(width),
             flagged=i & 1, pay=int(rng.randrange(3) != 0), paused=int(station and i % 8 < 3))
    for tag in tuple(waiting):
        step(ticket=tag, amount=(1 << width) - 1, flagged=1)
    for _ in range(len(order) + 2):
        step(pay=1)
    require(not order and not waiting and not replies, counts)
    for k in ("lodged", "paid", "blocked", "replace", "cancelled", "duplicate", "unassigned"):
        require(counts[k] > 0, (k, counts))
    if depth > 1:
        require(counts["out_of_order"] > 0, counts)
    if station:
        require(counts["returned_paused"] > 0, counts)
    return frames, dict(counts)
