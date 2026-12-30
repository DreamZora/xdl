"""A lane queue around the independent, unbounded transfer-count oracle."""
from collections import Counter, deque
from types import SimpleNamespace

from experiments.rtl_map.audit import require
from experiments.stage8c import Design
from experiments.stage8c.oracle import Crossing


def calendar(top, N, D, W=11):
    packets = top == "packets"
    inputs = dict(clk_src=1, clk_dst=1, rst=1)
    outputs = dict(grouped=1, room=1, batch_in=N * W, available=1, take=1, batch_out=N * W)
    if packets:
        inputs.update(s_tdata=8, s_tkeep=1, s_tlast=1, s_tvalid=1, m_tready=1)
        outputs.update(s_tready=1, m_tvalid=1, m_tkeep=1, m_tlast=1, m_tdata=8)
    else:
        inputs.update(src_data=W, src_valid=1, dst_ready=1)
        outputs.update(src_ready=1, dst_valid=1, dst_data=W, negatives=8)
    # Match CLI first-signal order when a faulty event changes several outputs together.
    outputs = dict(sorted(outputs.items()))
    design = SimpleNamespace(name=top, top=top, inputs=inputs, outputs=outputs)
    queue = Crossing(Design("AsyncFifo", N * W, D))
    events, tx, rx, pending = [], [], deque(), deque()
    stats = Counter()
    offer = None
    negatives = pad = 0

    def observe(pins, consume):
        q = queue.outputs()
        full = len(tx) == N
        ready = queue.src_edges >= 3 and (not full or q["ready_in"])
        word = sum(value << (i * W) for i, value in enumerate(tx)) if full else 0
        first = rx[0] if rx else 0
        retire = consume or (packets and not first)
        take = queue.dst_edges >= 3 and (not rx or len(rx) == 1 and retire)
        result = dict(grouped=int(full), room=q["ready_in"], batch_in=word, available=q["valid_out"],
                      take=int(take), batch_out=q["data_out"])
        if packets:
            result.update(s_tready=int(ready and not pad), m_tvalid=first >> 10, m_tlast=first >> 9 & 1,
                          m_tkeep=first >> 8 & 1, m_tdata=first & 255)
        else:
            result.update(src_ready=int(ready), dst_valid=int(bool(rx)), dst_data=first, negatives=negatives)
        events.append((pins, result))
        return ready, result

    def reset():
        nonlocal negatives, pad, offer
        stats["cancelled"] += len(pending)
        offer = None
        pad = negatives = 0
        pending.clear()
        tx.clear()
        rx.clear()
        for rst in (1, 0):
            queue.step(rst_n=1 - rst)
            observe(dict.fromkeys(inputs, 0) | dict(rst=rst), False)

    def tick(src=True, dst=True, issue=True, consume=True, last=False):
        nonlocal negatives, pad, offer
        if issue and offer is None:
            i = stats["accepted"] + 1
            # KEEP=0 denotes a real null byte, not a pad lane.
            if packets:
                offer = 1024 + int(last) * 512 + int(i % 4 != 0) * 256 + i * 77 % 256
            else:
                offer = i * 139 % (1 << W) if i % 5 else 0
        value = offer or 0
        valid = int(offer is not None)
        pins = dict(clk_src=0, clk_dst=0, rst=0)
        if packets:
            pins.update(s_tdata=value & 255, s_tkeep=value >> 8 & 1, s_tlast=value >> 9 & 1,
                        s_tvalid=valid, m_tready=int(consume))
        else:
            pins.update(src_data=value, src_valid=valid, dst_ready=int(consume))
        ready, old = observe(pins, consume)
        if dst:
            if rx and (consume or packets and not rx[0]):
                word = rx.popleft()
                if packets and not word:
                    stats["padding_out"] += 1
                else:
                    require(pending.popleft() == word, "lost, duplicated or reordered item")
                    stats["delivered"] += 1
                    if packets:
                        stats["last"] += word >> 9 & 1
                        stats["keep_zero"] += 1 - (word >> 8 & 1)
                    else:
                        negatives = (negatives + (word >> (W - 1))) % 256
                stats["replace_rx"] += int(not rx and old["available"])
            elif rx:
                stats["stalled"] += 1
            if old["take"] and old["available"]:
                require(not rx, "premature refill")
                rx.extend(old["batch_out"] >> (i * W) & ((1 << W) - 1) for i in range(N))
        if src:
            sent = old["grouped"] and old["room"]
            if sent:
                tx.clear()
            if ready and pad:
                tx.append(0)
                pad -= 1
                stats["padding_in"] += 1
            elif ready and valid:
                tx.append(value)
                pending.append(value)
                stats["accepted"] += 1
                stats["replace_tx"] += int(sent)
                if packets and pins["s_tlast"]:
                    pad = N - len(tx)
                offer = None
        queue.step(clk_src=int(src), clk_dst=int(not dst), valid_in=old["grouped"],
                   data_in=old["batch_in"], ready_out=old["take"])
        observe(pins | dict(clk_src=int(src), clk_dst=int(dst)), consume)
        queue.step(clk_src=0, clk_dst=1)
        observe(pins, consume)
        require(len(tx) <= N and len(rx) <= N, "lane overflow")

    reset()
    # Source-only progress, no peer release. Cancel a partial group with both clocks stopped.
    for _ in range(N + 2):
        tick(dst=False, last=packets)
    require(len(tx) == N - 1 and not queue.queued, "partial group mismatch")
    reset()
    for _ in range(N * (D + 3) + 12):
        tick(consume=False)
    require(len(pending) == N * (D + 2), "must fill both local slots and the FIFO")
    reset()
    for a, b in ((2, 5), (5, 2)):
        goal = stats["accepted"] + 24 * N
        for t in range(5000):
            src, dst = t % a == 0, t % b == 0
            if src or dst:
                tick(src, dst, stats["accepted"] < goal and t % 9 < 7, t % 11 < 7,
                     last=stats["accepted"] % 7 in (0, 3) or stats["accepted"] + 1 == goal)
            if stats["accepted"] == goal and not (pending or tx or rx or queue.queued or pad):
                break
        else:
            raise ValueError("failed to drain")
    require(stats["accepted"] == stats["cancelled"] + stats["delivered"], stats)
    require(stats["delivered"] == 48 * N, stats)
    require(all(stats[key] for key in ("replace_tx", "replace_rx", "stalled")), stats)
    if packets:
        require(stats["last"] and stats["keep_zero"] and (N == 1 or stats["padding_out"]), stats)
    return design, events, dict(events=len(events), items=dict(stats), batches=dict(queue.totals))
