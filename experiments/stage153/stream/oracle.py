"""Track the earliest possible delivery time of each queued symbol."""
from collections import deque
import json
from random import Random

CONFIGS = {"default": (4, 2), "irregular": (7, 5), "stress": (4, 99)}


def oracle(width, depth):
    rng = Random(153)
    marker = (1 << width) - 1
    singles = quotes = sent = blocked = cancelled = 0
    pending = None
    sequence, queue, delivery = [], deque(), deque()

    def observe(tick, ready):
        valid = int(bool(queue) and tick >= queue[0][0])
        return dict(ready=int(pending is None and (len(queue) < depth or (ready and valid))),
                    dst_valid=valid, dst_payload=queue[0][1] if valid else 0)

    # Backpressure before the long run and a reset in the middle of a quote.
    active = 160 + 2 * depth
    offered = False
    for i in range(active + depth + 5):
        rst = int(i in (0, 3, 85 + depth))
        ready = int(i >= active or (i > 4 and i % 11 > 2))
        if not offered:
            offered = i < active and i % 13 != 5
            tail = int(i % 9 == 2)
            data = marker if i % 7 == 4 else rng.randrange(marker + 1)
        pins = dict(rst=rst, offered=int(offered), data=data, tail=tail, dst_ready=ready)
        row = {"inputs": pins}
        before = observe(i, ready)
        if i:
            row["before"] = before
        if rst:
            cancelled += len(delivery)
            queue.clear()
            delivery.clear()
            pending = None
            offered = False
        else:
            if before["dst_valid"] and ready:
                if delivery.popleft() != queue.popleft()[1]:
                    raise ValueError("output order")
                sent += 1
            if pending is not None and len(queue) < depth:
                queue.append((i + depth, pending))
                pending = None
            if offered and before["ready"]:
                if data == marker or tail:
                    pending = (tail << width) + data
                    queue.append((i + depth, marker))
                    delivery.extend((marker, pending))
                    quotes += 1
                else:
                    queue.append((i + depth, data))
                    delivery.append(data)
                    singles += 1
                offered = False
            if offered:
                blocked += 1
        row["expect"] = observe(i + 1, ready)
        sequence.append(row)
    if delivery or queue or pending is not None or singles + 2 * quotes != sent + cancelled:
        raise ValueError("transaction balance")
    return sequence, dict(singles=singles, quoted=quotes, blocked=blocked, sent=sent, cancelled=cancelled)


def encode(rows):
    return "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows)
