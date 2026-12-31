"""Model deadlines and capacity by transaction without inspecting any Xumi register."""
from collections import Counter, deque
from hashlib import sha256
from random import Random

from xumi_tools.project import encoded
from ..baselines.fixed import directed, result
from . import STAGES, require

SEED = 41032
BURST = ((64, 64, 0), (64, -64, 128), (1, 1, -129), (-4, 1, 128), *directed())
IDLE = (None, 1, 0)


def requests():
    """Fixed pins for both capacities. Offer through stalls only after filling both."""
    yield None, 1, 1
    for item in BURST:
        yield item, 1, 0
    yield from [IDLE]*4
    for i in range(4):
        yield (64, 2*(i+1), 0), 1, 0
    yield from [((64, 22, 0), 0, 0)]*7
    yield (64, 22, 0), 1, 0
    yield from [IDLE]*4
    for ready in (0, 1):
        for fill in range(1, 5):
            for i in range(fill):
                yield (64, 2*(i+1), 256), 1, 0
            yield (-128, -128, 0), ready, 1
            yield (64, -2, 0), 1, 0
            yield from [IDLE]*4

    rng = Random(SEED)
    for section in range(8):
        for _ in range(64):
            if rng.randrange(2):
                yield None, rng.randrange(2), 0
            for _ in range(4):
                yield (rng.randrange(256), rng.randrange(256), rng.randrange(65536)), 1, 0
            value = (rng.randrange(256), rng.randrange(256), rng.randrange(65536))
            yield from [(value, 0, 0)]*rng.randrange(6)
            yield value, 1, 0
        if section < 7:
            yield None, section % 2, 1
    yield from [IDLE]*4


def reference(stages):
    require(stages in STAGES, stages)
    pending, transactions, events = deque(), [], []
    stats = Counter()
    held = None
    consecutive = 0

    def observe(edge, ready):
        valid = bool(pending and pending[0]["accepted"] + stages <= edge)
        return dict(ready_in=int(ready or len(pending) < stages),
                    valid_out=int(valid), seq_out=pending[0]["seq"] if valid else 0,
                    y=pending[0]["value"] if valid else 0)

    for n, (item, ready, rst) in enumerate(requests(), 1):
        a, b, addend = item or (0, 0, 0)
        pins = dict(rst=rst, ready_out=ready, valid_in=int(item is not None), a=a & 255,
                    b=b & 255, addend=addend & 65535, seq_in=len(transactions)+1 if item else 0)
        require(held is None or rst or held == item, f"source changed on cycle {n}")
        before = observe(n, ready)
        accepted = not rst and before["ready_in"] and item is not None
        delivered = not rst and before["valid_out"] and ready
        held = item if not (rst or accepted) else None
        if n == 1:
            require(rst and ready, "first sample requires reset and a ready consumer")
            before = dict(ready_in=1, valid_out=None, seq_out=None, y=None)
        if rst:
            stats["reset_at_capacity"] += len(pending) == stages
            stats["reset_while_ready"] += bool(before["valid_out"] and ready)
            stats["reset_while_stalled"] += bool(before["valid_out"] and not ready)
            for transaction in pending:
                transaction["reset"] = n
            stats["cancelled"] += len(pending)
            pending.clear()
        else:
            stats["input_blocked"] += held is not None
            stats["output_blocked"] += bool(before["valid_out"] and not ready)
            stats["exchange"] += bool(delivered and accepted)
            if delivered:
                head = pending.popleft()
                require(head["visible"] < n, "premature delivery")
                head["delivered"] = n
                stats["delivered"] += 1
            if accepted:
                transaction = dict(seq=pins["seq_in"], accepted=n, value=result(pins))
                pending.append(transaction)
                transactions.append(transaction)
        consecutive = consecutive+1 if delivered else 0
        stats["max_burst"] = max(stats["max_burst"], consecutive)
        stats["peak"] = max(stats["peak"], len(pending))
        after = observe(n+1, ready)
        if after["valid_out"] and "visible" not in pending[0]:
            pending[0]["visible"] = n
        for clk, view in enumerate((before, after)):
            events.append(dict(inputs=dict(pins, clk=clk), expect=view))
    require(not pending and held is None, "undrained")
    stats["accepted"] = len(transactions)
    require(stats["accepted"] == stats["cancelled"] + stats["delivered"], "lost request")
    require(stats["peak"] == stages and all(stats.values()), stats)
    require(stats["max_burst"] >= len(BURST), "lost throughput")
    return events, transactions, dict(stats)


def summary(transactions):
    return dict(
        transactions=sha256(encoded(transactions)).hexdigest(),
        visible_after=dict(Counter(str(t["visible"]-t["accepted"]) for t in transactions
                                   if "visible" in t)),
        delivered_after=dict(Counter(str(t["delivered"]-t["accepted"]) for t in transactions
                                     if "delivered" in t)),
    )


def transfers(events, outputs):
    """Reconstruct accepted and cancelled sequence numbers solely from observed handshakes."""
    require(len(outputs) == len(events) and len(events) % 2 == 0, "incomplete trace")
    pending, transactions = deque(), []
    previous = None

    def view(pins):
        return pins["valid_out"], pins["seq_out"], pins["y"]

    for n, (before, after) in enumerate(zip(outputs[::2], outputs[1::2], strict=True), 1):
        row = events[2*n-2]["inputs"]
        # ready_in is combinational. The registered response may only change on an edge.
        if previous is not None:
            require(view(before) == view(previous), f"response changed before edge {n}")
            if before["valid_out"] and not (row["ready_out"] or row["rst"]):
                require(view(after) == view(before), f"response changed while blocked {n}")
        previous = after
        if row["rst"]:
            for entry in pending:
                entry["reset"] = n
            pending.clear()
        else:
            if before["valid_out"] and row["ready_out"]:
                require(pending and pending[0].get("visible", n) < n, f"unexpected delivery {n}")
                pending.popleft()["delivered"] = n
            if before["ready_in"] and row["valid_in"]:
                entry = dict(seq=row["seq_in"], accepted=n, value=result(row))
                pending.append(entry)
                transactions.append(entry)
        if after["valid_out"]:
            require(pending and (pending[0]["seq"], pending[0]["value"]) ==
                    (after["seq_out"], after["y"]), f"wrong head at cycle {n}")
            pending[0].setdefault("visible", n)
        else:
            require(view(after) == (0, 0, 0), f"nonzero invalid response {n}")
    require(not pending, "pending transactions")
    return transactions
