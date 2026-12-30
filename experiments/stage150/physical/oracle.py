"""Independent transfer timing and conserved item counts for the adapter contract."""
from collections import Counter, deque
from types import SimpleNamespace

from experiments.rtl_map.audit import require
from experiments.stage8c import Design
from experiments.stage8c.oracle import Crossing


def pins(clocks):
    return SimpleNamespace(top="relay", name="relay",
                           inputs=dict(clocks, rst=1, src_valid=1, src_data=8, dst_ready=1),
                           outputs=dict(dst_data=8, dst_valid=1, src_ready=1))


def payload(ordinal):
    directed = (165, 165, 0, 255, 11, 139)
    return directed[ordinal] if ordinal < len(directed) else (ordinal * 143) % 256


def sync(latency):
    """A queued item matures at its release time, blocked only by earlier items."""
    queue, pending = deque(), None
    stats = Counter()
    vectors, delivered = [], []
    fault = None

    def tick(take=True, issue=True, reset=False):
        nonlocal pending, fault
        cycle = len(vectors) + 1
        if issue and pending is None:
            pending = payload(stats["accepted"])
        row = dict(inputs=dict(rst=int(reset), src_valid=int(pending is not None),
                               src_data=pending or 0, dst_ready=int(take)))

        def observe(t):
            visible = queue and queue[0][0] <= t
            return dict(dst_data=queue[0][1] if visible else 0,
                        dst_valid=int(bool(visible)), src_ready=int(len(queue) < 3 or take))

        if vectors:
            row["before"] = observe(cycle)
        if reset:
            stats["cancelled"] += len(queue)
            queue.clear()
            pending = None
        else:
            old = row["before"]
            if old["dst_valid"] and take:
                _, word = queue.popleft()
                delivered.append(word)
                if not stats["delivered"]:
                    stats["first_delay"] = cycle - fault
                stats["delivered"] += 1
                if pending is not None and len(queue) == 2:
                    stats["replace"] += 1
            elif old["dst_valid"]:
                stats["stalled"] += 1
            if pending is not None:
                if old["src_ready"]:
                    if fault is None:
                        fault = cycle
                    stats["accepted"] += 1
                    queue.append((cycle + latency, pending))
                    pending = None
                else:
                    stats["blocked"] += 1
        row["expect"] = observe(cycle + 1)
        vectors.append(row)

    tick(reset=True)
    for _ in range(10):
        tick()
    for _ in range(4):
        tick(issue=False)
    for _ in range(9):
        tick(take=False)
    require(len(queue) == 3, "stalled capacity")
    tick(reset=True)
    for i in range(80):
        tick(issue=i % 7 != 4)
    for _ in range(5):
        tick(issue=False)
    # Saturate both adapters before allowing retirement. The following
    # offers are then identical even though no-stall latency differs.
    for _ in range(6):
        tick(take=False)
    for i in range(80):
        tick(take=i % 11 < 7)
    for _ in range(10):
        tick(issue=False)
    require(not queue and pending is None, "failed to drain")
    require(stats["first_delay"] == latency and stats["cancelled"] == 3, stats)
    require(all(stats[k] for k in ("replace", "stalled", "blocked")), stats)
    require(stats["accepted"] == stats["delivered"] + stats["cancelled"], stats)
    return pins(dict(clk=1)), vectors, dict(stats), delivered, fault


def crossing():
    """Invert stage 8c's receive clock so both active edges are rising."""
    q = Crossing(Design("AsyncFifo", 8, 4))
    vectors, delivered = [], []
    pending = first_in = first_out = fault = None

    def edge(src=0, dst=0, take=0, reset=0):
        nonlocal pending, first_in, first_out, fault
        old = q.outputs()
        valid, word = int(pending is not None), pending or 0
        row = dict(clk_src=src, clk_dst=dst, rst=reset, src_valid=valid,
                   src_data=word, dst_ready=take)
        _, new = q.step(clk_src=src, clk_dst=1 - dst, rst_n=1 - reset,
                        valid_in=valid, data_in=word, ready_out=take)
        vectors.append(dict(inputs=row, expect=dict(src_ready=new["ready_in"],
                            dst_valid=new["valid_out"], dst_data=new["data_out"])))
        if reset:
            pending = None
            return
        if src and valid and old["ready_in"]:
            pending = None
            if first_in is None:
                first_in, fault = q.dst_edges, len(vectors)
        if dst and take and old["valid_out"]:
            delivered.append(old["data_out"])
            if first_out is None:
                first_out = q.dst_edges

    def tick(src=1, dst=1, issue=True, take=1):
        nonlocal pending
        if issue and pending is None:
            pending = payload(q.totals["accepted"])
        edge(take=take)
        edge(src, dst, take)
        edge(take=take)

    edge(reset=1)
    for _ in range(5):
        tick(dst=0)
    require(not q.queued, "opened without receiver clock")
    for _ in range(15):
        tick()
    for _ in range(14):
        tick(take=0)
    require(len(q.queued) == 4 and q.outputs()["valid_out"], "stalled capacity")
    edge(reset=1)
    for _ in range(6):
        tick(src=0)
    for a, b in ((2, 5), (5, 2), (1, 1)):
        for i in range(120):
            tx, rx = int(i % a == 0), int(i % b == 0)
            if tx or rx:
                tick(tx, rx, issue=i % 7 != 4, take=int(i % 11 < 8))
    for _ in range(18):
        tick(issue=False)
    stats = q.totals
    require(not q.queued and pending is None, "failed to drain")
    require(first_out - first_in == 3 and stats["cancelled"] == 4, stats)
    require(stats["accepted"] == stats["delivered"] + stats["cancelled"], stats)
    require(all(stats[k] for k in ("both_transfers", "blocked_output", "blocked_input")), stats)
    require(len(delivered) == stats["delivered"], stats)
    stats["first_delay"] = first_out - first_in
    return pins(dict(clk_src=1, clk_dst=1)), vectors, dict(stats), delivered, fault
