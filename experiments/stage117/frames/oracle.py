"""Cycle oracle for two independent encoders and one ordered metadata source."""

from collections import Counter, deque
from random import Random

from experiments.stage13.cases import Case
from experiments.stage78lang import require
from experiments.stage97.additions.gear.oracle import Stream


def project(w, o, n):
    gearbox = Stream(w + 2, o)
    stages = [None] * n
    preferred, locked = 0, None
    symbol = tag = None
    mask = (1 << w) - 1
    rows, counts = [], Counter()
    unpaid = deque()

    def observe():
        # Compute each stage's next occupancy by moving the last item first.
        future = stages.copy()
        if pins["take_data"]:
            future[-1] = None
        for j in range(n - 1, 0, -1):
            if future[j] is None and not (pins["stop"] >> j & 1):
                future[j], future[j - 1] = stages[j - 1], None
        ready = int(not pins["flush"] and future[0] is None and not pins["stop"] & 1)
        output = gearbox.sample(ready)
        if ready and output["valid_out"]:
            future[0] = (output["data_out"], output["count_out"], output["last_out"])
        # Reset can withdraw a stalled request before the reset edge.
        first = preferred if locked is None else locked
        selected = next((k for k in (first, 1 - first) if pins["requests"] & (1 << k)), None)
        pair = symbol is not None and tag is not None
        discard = int(pair and tag >> 3 == 1)
        pop = bool(pair and (discard or output["ready_in"]))
        grant = selected is not None and (symbol is None or pop)
        word, size, tail = stages[-1] or (0, 0, 0)
        pre = dict(taken=(1 << selected) if grant else 0, source_b=int(selected == 1),
                   ready_meta=int(tag is None or pop), filtered=discard,
                   valid=int(not pins["flush"] and stages[-1] is not None),
                   data=word, count=size, last=tail)
        return pre, selected, pop, output, future, ready

    def step():
        nonlocal preferred, locked, symbol, tag, stages
        pre, selected, pop, output, future, ready = observe()
        if pins["rst"]:
            counts["reset_symbols"] += int(symbol is not None)
            counts["reset_tags"] += int(tag is not None)
            counts["reset_bits"] += len(unpaid)
            unpaid.clear()
            gearbox.bits.clear()
            preferred, locked = 0, None
            symbol = tag = None
            stages = [None] * n
        elif pins["flush"]:
            # Only withdraw a whole, unpublished frame. Never flush a half pair.
            require(not gearbox.bits and symbol is None and tag is None and
                    not pins["requests"] and not pins["meta_valid"], "nonempty ingress")
            require(len(unpaid) == w + 2 and unpaid[-1][1], "not a complete candidate frame")
            counts["flush_bits"] += len(unpaid)
            unpaid.clear()
            stages = [None] * n
        else:
            stages = future
            if pre["valid"] and pins["take_data"]:
                size = pre["count"]
                bits = [unpaid.popleft() for _ in range(size)]
                require(not any(last for _, last in bits[:-1]), "frame overlap")
                require(bits[-1][1] == pre["last"] and (pre["last"] or size == o),
                        "bad tail or count")
                require(sum(bit << i for i, (bit, _) in enumerate(bits)) == pre["data"],
                        "symbol order")
                counts["delivered_bits"] += size
                counts["frames"] += pre["last"]
                counts["short_tails"] += int(size < o)
            counts["stalled_output"] += int(pre["valid"] and not pins["take_data"])
            counts["stalled_input"] += int(selected is not None and not pre["taken"])
            counts["double_refill"] += int(pop and bool(pre["taken"]) and pins["meta_valid"])
            counts["filtered"] += pre["filtered"]
            counts["filtered_while_blocked"] += int(pre["filtered"] and not output["ready_in"])
            keep = pop and not pre["filtered"]
            item, last = 0, 0
            if keep:
                last = tag >> 4
                # The dictionary is transmitted first, then the transformed symbol.
                code = mask - symbol if tag & 4 else symbol
                item = code * 4 + tag % 4
                counts["kept"] += 1
                counts["protected_tails"] += int(last and tag & 8 != 0)
                unpaid.extend([(tag & 1, False), (tag >> 1 & 1, False)])
                unpaid.extend(((code >> i) & 1, last and i == w - 1) for i in range(w))
            gearbox.step(dict(rst=0, ready_out=ready, valid_in=keep,
                              data_in=item, last_in=last), output)
            if pop:
                symbol = tag = None
            if pre["taken"]:
                counts[f"lane_{selected}"] += 1
                symbol = pins["symbols"] >> (w * selected) & mask
                preferred, locked = 1 - selected, None
            elif selected is not None:
                locked = selected
            if pre["ready_meta"] and pins["meta_valid"]:
                counts["accepted_tags"] += 1
                tag = pins["meta"]

        require(len(unpaid) == len(gearbox.bits) + sum(s[1] for s in stages if s), "bit balance")
        rows.append((pins, observe()[0], pre))
        return pre

    # Cancel an unpublished frame in the output slots, then an unpaired token.
    idle = dict(rst=0, requests=0, symbols=0, meta_valid=0, meta=0, stop=0, flush=0, take_data=0)
    for changes in [dict(rst=1), dict(requests=1, symbols=1, meta_valid=1, meta=30),
                    *([{}] * (n + 4)), dict(flush=1, take_data=1),
                    dict(requests=1, symbols=mask), dict(rst=1)]:
        pins = idle | changes
        step()

    rng = Random(1170 + w)
    for epoch, length in enumerate((83, 137, 512)):
        # Compete continuously, interrupt a burst, then fully drain a finite job.
        budget = [34, 34, 68] if epoch == 2 else [length] * 3
        held = [None, None, None]
        grants = []
        for t in range(length):
            for j in range(3):
                if held[j] is None and budget[j] and (not epoch or rng.randrange(4)):
                    if j < 2:
                        held[j] = rng.getrandbits(w)
                    else:
                        final = budget[j] % 4 == 1
                        held[j] = rng.getrandbits(4) | (int(final) << 4)
                    budget[j] -= 1
            a, b, meta = held
            pins = dict(idle, requests=int(a is not None) + 2 * int(b is not None),
                        symbols=(a or 0) + ((b or 0) << w), meta_valid=int(meta is not None),
                        meta=meta or 0, stop=rng.randrange(1 << n) if epoch and t < 280 else 0,
                        take_data=int(t >= 280 or (rng.randrange(4) > 0 if epoch else t > 13)))
            pre = step()
            if pre["taken"]:
                grants.append(pre["source_b"])
                held[pre["source_b"]] = None
            if pre["ready_meta"]:
                held[2] = None
            if not any(budget) and held == [None] * 3 and not unpaid and symbol is tag is None:
                break
        if epoch == 0:
            require(len(grants) > 8 and grants == [i % 2 for i in range(len(grants))], grants)
            counts["contested_grants"] = len(grants)
        if epoch != 2:
            pins = dict(idle, rst=1)
            step()
        else:
            require(not any(budget) and held == [None] * 3 and not unpaid and symbol is tag is None,
                    "did not drain")
    paired = counts["kept"] + counts["filtered"]
    require(counts["lane_0"] + counts["lane_1"] == paired + counts["reset_symbols"], counts)
    require(counts["accepted_tags"] == paired + counts["reset_tags"], counts)
    require(counts["kept"] * (w + 2) ==
            sum(counts[k] for k in ("delivered_bits", "reset_bits", "flush_bits")), counts)
    require(all(counts[k] for k in ("short_tails", "filtered", "protected_tails", "stalled_input",
                                     "stalled_output", "double_refill", "reset_bits")), counts)
    inputs = dict(clk=1, rst=1, requests=2, symbols=2*w, meta_valid=1, meta=5, stop=n,
                  flush=1, take_data=1)
    outputs = dict(taken=2, source_b=1, ready_meta=1, filtered=1, valid=1,
                   data=o, count=o.bit_length(), last=1)
    return Case("code_frames", dict(W=w, O=o, N=n), inputs, outputs, rows), dict(counts)
