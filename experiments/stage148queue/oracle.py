"""Model queues by accepted words, never by DUT pointer values or prefetch data."""
from collections import Counter, deque
from random import Random

from experiments.stage78lang import require


def ports(top, params):
    w = params.get("W", 8)
    inputs = dict(clk=1, rst=1, src_data=w, src_valid=1, dst_ready=1)
    outputs = dict(src_ready=1, dst_data=w, dst_valid=1, used=params["D"].bit_length())
    if top == "motion":
        outputs["position"] = w
    if top == "relay":
        outputs.update(lines=4, receipt=3)
    return inputs, outputs


def vectors(top, params):
    width, limit = params.get("W", 8), params["D"]
    # capacity, combinational forward, same-edge admission on full pop
    cuts = {1: (1, False, True), 2: (1, True, False),
            3: (2, False, False), 4: (0, True, True)}
    cap, bypass, replace = cuts[params["MODE"]]
    direct, refill = params["EMPTY"] == 2, params["FULL"] == 1
    gate, memory, ledger = deque(), deque(), deque()
    counts = Counter()
    rng = Random(148)
    effects = {k: 0 for k in list(ports(top, params)[1])[4:]}

    def view(item, take):
        accept_mid = len(memory) < limit or (refill and take)
        room = len(gate) < cap or (replace and accept_mid)
        mid = gate[0] if gate else item if bypass else None
        out = memory[0] if memory else mid if direct else None
        return (dict(src_ready=int(room), dst_data=out if out is not None else 0,
                     dst_valid=int(out is not None), used=len(memory), **effects),
                mid if accept_mid else None)

    def apply(data):
        if top == "motion":
            step = data if data < (1 << (width - 1)) else data - (1 << width)
            counts["negative"] += int(step < 0)
            effects["position"] = (effects["position"] + step) % (1 << width)
        if top == "relay":
            effects["receipt"] = data // 32
            for bit in range(4):
                if (data >> bit) & 1:
                    if (data >> 4) & 1:
                        effects["lines"] |= 1 << bit
                    else:
                        effects["lines"] &= ~(1 << bit)
            counts["set" if data & 16 else "clear"] += 1

    rows, item = [], None
    for t in range(256 + 2 * (cap + limit + 1)):
        reset = t in (0, 31, 87, 191)
        # Fill without drainage, then maintain pressure with continuous pops.
        take = (t == 1 or 13 <= t <= 20 or t >= 256 or (t > 31 and rng.randrange(3) > 0))
        if item is None and t < 256 and (t <= 31 or rng.randrange(4)):
            item = rng.randrange(1 << width)
        before, exchange = view(item, take)
        data = rng.randrange(1 << width) if item is None else item
        row = dict(inputs=dict(rst=int(reset), src_data=data, src_valid=int(item is not None),
                               dst_ready=int(take)))
        if t:
            row["before"] = before
        accepted = item is not None and before["src_ready"]
        if reset:
            counts["cancelled"] += len(ledger)
            gate.clear()
            memory.clear()
            ledger.clear()
            effects.update(dict.fromkeys(effects, 0))
        else:
            receive = take and before["dst_valid"]
            if len(memory) == limit and receive:
                counts["full_pop"] += 1
                counts["replace"] += int(exchange is not None)
            if not memory and receive:
                counts["direct"] += 1
            counts["input_wait"] += int(item is not None and not accepted)
            counts["output_wait"] += int(before["dst_valid"] and not take)
            if accepted:
                counts["accepted"] += 1
                ledger.append(item)
                gate.append(item)
            if exchange is not None:
                require(gate.popleft() == exchange, ("cut", t))
                memory.append(exchange)
            if receive:
                counts["delivered"] += 1
                delivered = memory.popleft()
                require(ledger.popleft() == delivered == before["dst_data"], ("FIFO", t))
                apply(delivered)
            require(len(memory) <= limit and len(gate) <= cap, t)
        row["expect"] = view(item, take)[0]
        rows.append(row)
        if reset or accepted:
            item = None
    require(not ledger and counts["accepted"] == counts["delivered"] + counts["cancelled"], counts)
    require(all(counts[k] for k in ("cancelled", "input_wait", "output_wait", "full_pop")), counts)
    require(bool(counts["direct"]) == direct and bool(counts["replace"]) == refill, counts)
    return rows, counts
