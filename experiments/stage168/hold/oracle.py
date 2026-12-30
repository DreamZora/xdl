"""Select terminals by cyclic search; search accepted bytes as whole strings."""
from collections import Counter
from random import Random

from experiments.stage78lang.replay import require


def progress(text):
    if b"ABA" in text:
        return 3
    if text.endswith(b"AB"):
        return 2
    return int(text.endswith(b"A"))


def workload(n, *, cancel, public=False):
    inputs = dict(clk=1, rst=1, online=1, offered=n, chars=8*n, tails=n, marks=n, run=1, room=1)
    outputs = dict(grant=n, accepted=n, octet=8, marked=1, result_valid=1, found=1, history=2)
    rows, counts = [], Counter()
    pending = {}
    text = b""
    cursor, owner = 0, None
    age = [0] * n

    def choose():
        if owner is not None:
            return owner if owner in pending else None
        return next((i % n for i in range(cursor, cursor+n) if i % n in pending), None)

    def observe(reset, run, room):
        lane = None if reset else choose()
        item, last, flag = pending.get(lane, (0, 0, 0))
        mask = 0 if lane is None else 1 << lane
        report = int(run and last and not (cancel and flag))
        take = run and (not report or room)
        return dict(grant=mask, accepted=mask if take else 0, octet=item, marked=int(flag),
                    result_valid=report, found=int(report and b"ABA" in text + bytes([item])),
                    history=progress(text))

    def tick(new=None, *, run=1, room=1, reset=0):
        nonlocal cursor, owner, text
        if new:
            require(not pending.keys() & new.keys(), "overwrote stalled input")
            pending.update(new)
            counts["offers"] += len(new)
        # Invalid lanes deliberately carry nonzero marks, tails and data.
        pins = dict(rst=reset, online=1-reset, offered=sum(1 << i for i in pending),
                    chars=int.from_bytes(bytes(pending.get(i, (0xee,))[0]
                                               for i in range(n)), "little"),
                    tails=sum(pending.get(i, (0, 1, 1))[1] << i for i in range(n)),
                    marks=sum(pending.get(i, (0, 1, 1))[2] << i for i in range(n)),
                    run=run, room=room)
        pre = observe(reset, run, room)
        lane = choose()
        if reset:
            counts["reset_pending"] += len(pending)
            counts["reset_prefix_bytes"] += len(text)
            pending.clear()
            age[:] = [0] * n
            cursor, owner, text = 0, None, b""
        elif lane is None:
            counts["locked_gaps"] += int(owner is not None and bool(pending))
        elif not pre["accepted"]:
            counts["result_stalls"] += int(bool(pre["result_valid"]))
            counts["head_stalls"] += int(owner is None)
            owner = lane
        else:
            counts["accepted"] += 1
            item, last, flag = pending[lane]
            age[lane] = 0
            if (flag and cancel) or last:
                for i in pending:
                    if i != lane:
                        age[i] += 1
                        counts["max_skipped"] = max(counts["max_skipped"], age[i])
                        require(age[i] < n, "skipped too many complete commands")
                if flag and cancel:
                    counts["cancelled"] += 1
                    counts["cancel_over_tail"] += last
                    counts["cancel_without_room"] += 1-room
                    counts["discarded_bytes"] += len(text) + 1
                else:
                    counts["reported"] += 1
                    counts["hits"] += pre["found"]
                    counts["reported_bytes"] += len(text) + 1
                cursor, owner, text = (lane + 1) % n, None, b""
            else:
                owner, text = lane, text + bytes([item])
        row = dict(inputs=pins, expect=observe(reset, run, room))
        if rows:
            row["before"] = pre
        rows.append(row)
        if pre["accepted"]:
            del pending[lane]

    a, b, tail = (65, 0, 0), (66, 0, 0), (65, 1, 0)
    tick(reset=1)
    if public:
        tick({0: a, 1: tail})
        tick({0: b})
        tick({0: (65, 0, 1)}, room=0)
        tick()
        tick({2: (65, 1, 1)}, run=0)
        tick(room=0)
        tick({0: a})
        tick({0: b})
        tick({0: tail}, room=0)
        tick()
        return inputs, outputs, rows, counts

    # A late higher-priority request must wait through the owner's bubbles.
    tick({n-1: a}, run=0)
    tick({0: tail}, run=0)
    tick(room=0)
    tick()
    tick({n-1: a})
    tick({n-1: b})
    tick({n-1: tail}, room=0)
    tick(room=0)
    tick()
    tick()
    # Two commands AB | A cannot produce a match. A missing tail locks until reset.
    tick({0: a})
    tick({0: (66, 1, 0)})
    tick({1: tail})
    tick({2: a})
    tick({0: tail, 2: b})
    for _ in range(13):
        tick()
    tick(reset=1)
    # With a full set of continuing contenders every cycle must accept one byte.
    for _ in range(n * 5):
        tick({i: tail for i in range(n) if i not in pending})
        require(rows[-1]["before"]["accepted"], "full load bubble")
    tick(reset=1)

    rng = Random(16800 + n)
    for j in range(350):
        arrivals = {i: (rng.choice(b"AAABBC!"), rng.randrange(3) == 0, rng.randrange(7) == 0)
                    for i in range(n) if i not in pending and rng.randrange(3)}
        tick(arrivals, run=int(rng.randrange(4) != 0), room=rng.randrange(2),
             reset=int(j in (92, 201, 320)))
    tick(reset=1)
    require(counts["accepted"] + counts["reset_pending"] == counts["offers"], counts)
    require(counts["reported_bytes"] + counts["discarded_bytes"] + counts["reset_prefix_bytes"]
            == counts["accepted"], counts)
    require(counts["max_skipped"] == n-1 and counts["hits"] and counts["locked_gaps"]
            and counts["result_stalls"] and counts["head_stalls"], counts)
    if cancel:
        require(counts["cancel_over_tail"] and counts["cancel_without_room"], counts)
    return inputs, outputs, rows, counts
