"""Merge arbitration and an end-to-end ledger of retained, delivered and cancelled bits."""

from collections import Counter, deque
from random import Random

from experiments.stage13.cases import Case
from experiments.stage78lang import require
from experiments.stage97.additions.gear.oracle import Stream


def project(i, o, policy):
    rng = Random(108 + i)
    sources = [None, None]
    port, locked = 0, None
    gearbox = Stream(i, o)
    stages = [None, None]
    ledger = deque()
    rows, contended, counts = [], [], Counter()
    kept = 0

    def observe():
        future = stages.copy()
        if take:
            future[1] = None
        if future[1] is None and not stop & 2:
            future[1], future[0] = stages[0], None
        ready = future[0] is None and not stop & 1
        output = gearbox.sample(ready)
        if ready and output["valid_out"]:
            future[0] = (output["data_out"], output["count_out"], output["last_out"])
        lane = locked
        if lane is None:
            lane = next((j for j in (port, 1 - port) if sources[j] is not None), None)
        winner = 1 << lane if online and lane is not None else 0
        discard = bool(winner & pins["drop"])
        data, length, last = stages[1] or (0, 0, 0)
        before = dict(winner=winner, taken=winner if discard or output["ready_in"] else 0,
                      filtered=int(discard), valid=int(stages[1] is not None),
                      data=data, count=length, last=last)
        return before, lane, future, ready, output

    for t in range(360):
        rst = int(t in (0, 60, 141, 229))
        online = int(not rst and t not in (11, 115, 182))
        stop = (1 if 4 <= t < 12 else 0) if t < 60 or t >= 300 else rng.randrange(4)
        take = int(t >= 300 or (t < 60 and t >= 16) or (t >= 60 and rng.randrange(3) > 0))
        for j in range(2):
            if sources[j] is None and 0 < t < 300 and (t < 60 or rng.randrange(3)):
                drop = int(t == 4 or (t > 12 and rng.randrange(4) == 0))
                sources[j] = rng.getrandbits(i), drop
        if t >= 300 and sources == [None, None] and kept % 3:
            sources[0] = (0, 0)  # Complete the last frame with actual accepted zeros.
        pins = dict(rst=rst, online=online, requests=0, words=0, drop=0, stop=stop, take_data=take)
        for j, transaction in enumerate(sources):
            if transaction is not None:
                value, flag = transaction
                pins["requests"] |= 1 << j
                pins["words"] |= value << (i * j)
                pins["drop"] |= flag << j
        before, lane, future, ready, output = observe()
        if rst:
            counts["cancelled_bits"] += len(ledger)
            ledger.clear()
            stages = [None, None]
            port, locked, kept = 0, None, 0
            gearbox.bits.clear()
        else:
            stages = future
            if before["valid"] and take:
                count = before["count"]
                bits = [ledger.popleft() for _ in range(count)]
                require(not any(end for _, end in bits[:-1]), ("mixed frames", t))
                require(bits[-1][1] == before["last"] and (before["last"] or count == o), t)
                require(before["data"] == sum(bit << b for b, (bit, _) in enumerate(bits)), t)
                counts["delivered_bits"] += count
                counts["frames"] += before["last"]
                counts["partial_tails"] += int(count < o)
            counts["stalled_output"] += int(before["valid"] and not take)
            push = bool(before["taken"] and not before["filtered"])
            if before["taken"]:
                counts[f"accepted_{lane}"] += 1
                if t < 60:
                    contended.append(lane)
                port = 1 - lane if policy == 2 else 0
                locked = None
            elif before["winner"]:
                locked = lane
                counts["stalled_input"] += 1
            word = 0
            if push:
                counts["kept"] += 1
                kept += 1
                word = sources[lane][0]
                ledger.extend(((word >> bit) & 1, kept % 3 == 0 and bit == i - 1)
                              for bit in range(i))
            if before["filtered"]:
                counts["filtered"] += 1
                counts["filtered_while_full"] += int(not output["ready_in"])
            gearbox.step(dict(rst=0, ready_out=ready, valid_in=push, data_in=word,
                              last_in=kept % 3 == 0), output)
        rows.append((pins, observe()[0], before))
        if rst:
            sources = [None, None]
        elif before["taken"]:
            sources[lane] = None

    expected = [index % 2 if policy == 2 else 0 for index in range(len(contended))]
    require(contended == expected and len(contended) >= 8, contended)
    require(not ledger and not gearbox.bits and not any(stages) and not any(sources), "drain")
    require(counts["accepted_0"] + counts["accepted_1"] == counts["kept"] + counts["filtered"], counts)
    require(i * counts["kept"] == counts["delivered_bits"] + counts["cancelled_bits"], counts)
    require(counts["partial_tails"] == (counts["frames"] if (3*i) % o else 0), counts)
    require(all(counts[k] for k in ("frames", "stalled_input", "stalled_output",
                                    "filtered_while_full", "cancelled_bits")), counts)
    ins = dict(clk=1, rst=1, online=1, requests=2, words=2*i, drop=2, stop=2, take_data=1)
    outs = dict(winner=2, taken=2, filtered=1, valid=1, data=o, count=o.bit_length(), last=1)
    case = Case("pack_stream", dict(I=i, O=o, P=policy), ins, outs, rows)
    return case, dict(counts, consecutive_grants=len(contended))
