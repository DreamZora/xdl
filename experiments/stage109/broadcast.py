"""Independent one-word broadcast oracle shared by 108 and 109.

Deliver the old word once per consumer. Accept another word on the last
delivery edge. Reset cancels remaining deliveries, even if both peers are
ready. The monitor sees raw pre-edge pins during reset; it ignores transfers.
"""
from random import Random


def vectors(width=8):
    """Return (inputs, before, after); first reset has no before expectation."""
    mask = (1 << width) - 1
    queues = [[], []]
    rows = []

    def drive(rst, valid, word, a, b):
        pins = dict(rst=rst, valid_in=valid, data_in=word & mask, ready_a=a, ready_b=b)

        def outputs():
            result = {}
            for name, queue in zip("ab", queues):
                result["valid_" + name] = int(bool(queue))
                result["data_" + name] = queue[0] if queue else 0
            result["ready_in"] = int(all(len(q) <= ready for q, ready in zip(queues, (a, b))))
            return result

        before = outputs() if rows else None
        for queue, ready in zip(queues, (a, b)):
            if rst:
                queue.clear()
            else:
                if ready and queue:
                    queue.pop()
                if valid and before["ready_in"]:
                    queue.append(pins["data_in"])
                assert len(queue) <= 1
        rows.append((pins, before, outputs()))

    drive(1, 1, mask, 1, 1)
    drive(0, 1, mask, 0, 0)
    drive(0, 1, 0, 1, 0)
    drive(0, 1, 0, 1, 0)  # duplicate A if the design only remembers one valid flag
    drive(0, 1, 0, 0, 1)  # lost replacement if ready misses the last delivery
    drive(0, 1, 1, 0, 1)
    drive(1, 1, 1, 1, 0)  # stale A if ready outranks reset
    drive(0, 0, 0, 1, 1)
    drive(0, 1, 1, 1, 1)
    drive(0, 1, 0, 1, 1)
    drive(0, 0, 0, 1, 1)
    rng = Random(109)
    for i in range(256):
        prev, obs, _ = rows[-1]
        if prev["valid_in"] and not prev["rst"] and not obs["ready_in"]:
            valid, data = 1, prev["data_in"]
        else:
            valid, data = rng.randrange(2), rng.getrandbits(width)
        drive(int(i % 53 == 52), valid, data, rng.randrange(2), rng.randrange(2))
    drive(1, 0, 0, 0, 0)
    drive(0, 0, 0, 1, 1)
    return rows
