"""Keep whole, signed sample tuples until a frame reaches an external pin."""
from random import Random
from types import SimpleNamespace

from experiments.rtl_map.audit import require
from experiments.stage8c import Design
from experiments.stage8c.oracle import Crossing


def calendar(n, w, depth):
    bits = n * (w + 8)
    pins = SimpleNamespace(
        top="acquire", name=f"acquire_{bits}",
        inputs=dict(clk_src=1, clk_dst=1, rst=1, src_data=bits, src_valid=1, dst_ready=1),
        outputs=dict(channel_id=4, delta=w, dst_data=bits, dst_valid=1, negative=1, src_ready=1, ticket=4),
    )
    # The queue tracks cumulative transfers sampled on a falling receiver edge.
    # Invert that level once, so both clocks at the DUT have rising active edges.
    counter = Crossing(Design("AsyncFifo", bits, depth))
    events = []
    frames = []
    pending = None
    rng = Random(143)
    ones, zeros = 0, 0

    def frame():
        half = 1 << (w - 1)
        return tuple((rng.randrange(16), rng.randrange(-half, half), rng.randrange(16))
                     for _ in range(n))

    def packed(samples):
        return sum(((sensor << (w + 4)) | ((delta % (1 << w)) << 4) | tag) << (i * (w + 8))
                   for i, (sensor, delta, tag) in enumerate(samples))

    def observe(src=0, dst=0, reset=0, take=0):
        nonlocal pending, ones, zeros
        valid_in = int(pending is not None)
        word = packed(pending) if valid_in else 0
        inputs = dict(clk_src=src, clk_dst=dst, rst=reset, src_data=word,
                      src_valid=valid_in, dst_ready=take)
        if reset:
            pending = None
        before = counter.outputs()
        _, after = counter.step(clk_src=src, clk_dst=1 - dst, rst_n=1 - reset,
                                valid_in=valid_in, data_in=len(frames), ready_out=take)
        if src and valid_in and before["ready_in"] and not reset:
            frames.append(pending)
            pending = None
        sensor = delta = tag = data = 0
        if after["valid_out"]:
            head = frames[after["data_out"]]
            data = packed(head)
            delta = head[0][1]
            sensor, _, tag = head[-1]
            if dst and take and before["valid_out"]:
                require(frames[before["data_out"]] != head, "consecutive frames must be distinct")
            zeros |= ~data
            ones |= data
        outputs = dict(src_ready=after["ready_in"], dst_valid=after["valid_out"],
                       dst_data=data, channel_id=sensor, ticket=tag,
                       delta=delta % (1 << w), negative=int(delta < 0))
        events.append((inputs, outputs))

    def tick(src=1, dst=1, offer=True, take=1):
        nonlocal pending
        if offer and pending is None:
            pending = frame()
        observe(take=take)
        observe(src, dst, take=take)
        observe(take=take)

    observe(reset=1)
    for _ in range(5):
        tick(dst=0)  # consumer held in reset
    require(not counter.queued, "peer released too early")
    for _ in range(depth + 7):
        tick(take=0)
    require(len(counter.queued) == depth and events[-1][1]["dst_valid"], "not full")
    observe(reset=1)  # cancel even with both clocks stopped
    for _ in range(8):
        tick(src=0)
    for period_tx, period_rx in ((1, 1), (2, 3), (3, 2)):
        for i in range(70):
            src, dst = int(i % period_tx == 0), int(i % period_rx == 0)
            if src or dst:
                tick(src, dst, i % 7 != 4, int(i % 9 < 6))
    for _ in range(20):
        tick(offer=False)

    totals = counter.totals
    require(len(frames) == totals["accepted"], totals)
    require(not counter.queued and pending is None, "failed to drain")
    require(totals["accepted"] == totals["delivered"] + totals["cancelled"]
            and totals["cancelled"] == depth, totals)
    require(all(totals[key] for key in ("blocked_input", "blocked_output", "simultaneous")), totals)
    require(ones & zeros == (1 << bits) - 1, "not every payload bit toggled")
    return pins, events, dict(totals)
