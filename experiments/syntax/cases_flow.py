"""Protocol reference vectors. Buffers also supply pre-edge handshake expectations.
Invalid outputs carry zero, including during bubbles and after a flush.
"""

from collections import deque
from random import Random


def pipeline(width):
    rng = Random(101)
    previous = None
    for cycle in range(160):
        rst = int(cycle in (0, 1, 4, 97))
        valid = int(cycle < 6 or rng.randrange(2))
        data = rng.getrandbits(width)
        # A token sampled by stage 1 on edge k reaches stage 2 on edge k+1.
        result = None if rst else previous
        previous = data if valid and not rst else None
        yield (
            dict(rst=rst, valid_in=valid, data_in=data),
            dict(valid_out=int(result is not None), data_out=result or 0),
        )


def buffer(width, depth):
    rng = Random(102)
    queue = deque()
    pending = None

    def outputs(ready):
        return dict(ready_in=int(len(queue) < depth or ready),
                    valid_out=int(bool(queue)), data_out=queue[0] if queue else 0)

    # Fill, stall, replace at capacity, drain, refill and reset while full.
    controls = [(1, 0)] * 6 + [(1, 1)] * 4 + [(0, 1)] * 3 + [(1, 0)] * 4
    controls += [(rng.randrange(2), rng.randrange(2)) for _ in range(175)]
    for cycle, (offer, ready) in enumerate(controls):
        rst = int(cycle in (0, 16, 117, 118))
        # A producer holds valid and data during backpressure.
        data = pending if pending is not None else rng.getrandbits(width)
        valid = int(pending is not None or offer)
        before = outputs(ready)
        if rst:
            queue.clear()
            pending = None
        else:
            # No bypass from an empty queue. A departure can free a slot.
            if ready and queue:
                queue.popleft()
            pending = data if valid else None
            if valid and len(queue) < depth:
                queue.append(data)
                pending = None
        # ready_in is the combinational result for the new occupancy.
        yield (
            dict(rst=rst, valid_in=valid, data_in=data, ready_out=ready),
            outputs(ready),
            before,
        )


def cases():
    for params in ({}, {"W": 1}, {"W": 17}):
        width = params.get("W", 8)
        yield "pipeline", params, list(pipeline(width))
        yield "elastic", params, list(buffer(width, 1))
        yield "fifo2", params, list(buffer(width, 2))
