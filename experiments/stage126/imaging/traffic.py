"""Track complete accepted tiles, independent of FIFO pointer encoding."""

from collections import Counter, deque
from types import SimpleNamespace

from experiments.rtl_map.audit import require
from experiments.stage8c import Design
from experiments.stage8c.oracle import Crossing


def slot(held, offer, take, stop=0):
    """One active edge under stable local inputs, including simultaneous replacement."""
    def pins(item):
        return dict(src_ready=int(not stop and (item is None or take)),
                    dst_valid=int(item is not None), dst_data=item or 0)

    before = pins(held)
    if take:
        held = None
    if before["src_ready"]:
        held = offer
    inputs = dict(rst=0, pause=stop, src_data=offer or 0, src_valid=int(offer is not None),
                  dst_ready=take)
    return held, dict(inputs=inputs, before=before, expect=pins(held))


def calendar(ROWS, COLS, W, D):
    width = ROWS * COLS * W
    inputs = dict(camera=1, display=1, rst=1, src_data=width, src_valid=1, pause=1, consume=1,
                  row=max(1, (ROWS - 1).bit_length()), col=max(1, (COLS - 1).bit_length()))
    outputs = dict(src_ready=1, room=1, present=1, valid=1, tile=width, hit=1, value=W, negative=1)
    design = SimpleNamespace(top="scan", name="scan", inputs=inputs, outputs=outputs)
    fifo = Crossing(Design("AsyncFifo", width, D))
    events, capture, show = [], [], []
    count = Counter()
    accepted = deque()
    tx = rx = offer = None
    serial = 0

    def observe(pins):
        q = fifo.outputs()
        ready = fifo.src_edges >= 3 and not pins["pause"] and (tx is None or q["ready_in"])
        row, col = pins["row"], pins["col"]
        hit = rx is not None and row < ROWS and col < COLS
        pixel = (rx >> (W * (row * COLS + col))) % (1 << W) if hit else 0
        events.append((pins, dict(src_ready=int(ready), room=q["ready_in"], present=q["valid_out"],
                                  valid=int(rx is not None), tile=rx or 0, hit=int(hit), value=pixel,
                                  negative=pixel >> (W - 1))))

    def reset():
        nonlocal tx, rx, offer
        count["cancelled"] += len(accepted)
        accepted.clear()
        # The synchronous controls sample one extra reset edge. The old offer
        # is visible before that edge, including the pending tile at restart.
        for local, held in ((capture, tx), (show, rx)):
            row = dict(inputs=dict(rst=1, pause=0, src_data=0, src_valid=0, dst_ready=0),
                       expect=dict(src_ready=1, dst_valid=0, dst_data=0))
            if local:
                row["before"] = dict(src_ready=int(held is None), dst_valid=int(held is not None),
                                     dst_data=held or 0)
            local.append(row)
        tx = rx = offer = None
        fifo.step(rst_n=0)
        idle = dict.fromkeys(inputs, 0)
        observe(idle | dict(rst=1))
        fifo.step(rst_n=1)
        observe(idle)

    def tick(camera, display, issue, consume, pause=0, row=0, col=0):
        nonlocal tx, rx, offer, serial
        if offer is None and issue:
            serial += 1
            offer = 0 if serial % 17 == 0 else serial * 0xC91FE04269AD287B9E3779B97F4A7C15 % (1 << width)
        pins = dict(camera=0, display=0, rst=0, src_data=offer or 0, src_valid=int(offer is not None),
                    pause=pause, consume=consume, row=row, col=col)
        observe(pins)
        before = events[-1][1]
        q = fifo.outputs()
        # Both sides and the FIFO see old values, even at coincident rising edges.
        send, take = tx, int(rx is None or consume)
        if display and fifo.dst_edges >= 2:
            if rx is not None:
                count["stalled"] += 1 - consume
                if consume:
                    require(accepted.popleft() == rx, "out of order")
                    count["delivered"] += 1
                    count["zero"] += int(rx == 0)
                    count["replace_rx"] += q["valid_out"]
                    count["negative"] += before["negative"]
                    count["miss"] += 1 - before["hit"]
            rx, local = slot(rx, q["data_out"] if q["valid_out"] else None, consume)
            show.append(local)
        if camera and fifo.src_edges >= 2:
            stop = int(fifo.src_edges < 3 or pause)
            tx, local = slot(tx, offer, q["ready_in"], stop)
            capture.append(local)
            if before["src_ready"] and offer is not None:
                accepted.append(offer)
                count["accepted"] += 1
                count["replace_tx"] += int(send is not None)
                offer = None
        fifo.step(clk_src=int(camera), clk_dst=int(not display), valid_in=int(send is not None),
                  data_in=send or 0, ready_out=take)
        observe(pins | dict(camera=int(camera), display=int(display)))
        fifo.step(clk_src=0, clk_dst=1)
        observe(pins)
        ordered = [x for x in (rx, *fifo.queued, tx) if x is not None]
        require(list(accepted) == ordered, "lost or duplicated tile")

    reset()
    for _ in range(6):
        tick(True, False, True, 0)
    require(len(accepted) == 1 and not fifo.queued, "display stopped before release")
    for _ in range(D + 12):
        tick(True, True, True, 0, row=1)
    require(len(accepted) == D + 2, "fill both slots and crossing")
    reset()
    for camera_period, display_period in ((2, 5), (5, 2)):
        goal = count["accepted"] + 48
        for t in range(1800):
            camera, display = t % camera_period == 0, t % display_period == 0
            if camera or display:
                tick(camera, display, count["accepted"] < goal and t % 9 < 7,
                     int(t % 13 < 8), int(t % 17 < 3),
                     t % (1 << inputs["row"]), (t // 3) % (1 << inputs["col"]))
            if count["accepted"] == goal and not accepted:
                break
        require(count["accepted"] == goal and not accepted and offer is None, "drain timeout")
    for _ in range(8):
        tick(False, True, False, 1)
    require(count["delivered"] == 96 and count["cancelled"] == D + 2, count)
    require(all(count[k] for k in ("replace_tx", "replace_rx", "stalled", "zero", "negative", "miss")), count)
    require(fifo.totals["both_transfers"] and fifo.totals["cancelled"] == D, fifo.totals)
    report = dict(events=len(events), capture=len(capture), show=len(show),
                  transactions=dict(count), crossing=dict(fifo.totals))
    return design, events, (capture, show), report
