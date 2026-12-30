"""Index-free queue models, with a separate stalled producer at each port."""
from collections import Counter, deque
from random import Random


# name: (capacity, combinational forwarding, replace a full slot)
def contracts(depth):
    return dict(f=(1, False, True), h=(1, True, False), b=(2, False, False),
                r=(depth, False, True), p=(depth, True, True))


def ports(width):
    inputs = dict(clk=1, rst=1)
    outputs = {}
    for k in contracts(3):
        inputs.update({f'offer_{k}': 1, f'label_{k}': width, f'take_{k}': 1})
        outputs.update({f'room_{k}': 1, f'valid_{k}': 1, f'data_{k}': width})
    return inputs, outputs


def trajectory(depth, *, upgrade=False, public=False):
    rules = contracts(depth)
    queues = {k: deque() for k in rules}
    sources = dict.fromkeys(rules)
    counts = {k: Counter() for k in rules}
    width = 13 if upgrade else 11
    rng = Random(7841 if public else 79334 + 17 * depth)
    rows = []

    def observe(pins):
        seen = {}
        for k, (limit, bypass, replace) in rules.items():
            q = queues[k]
            offer = sources[k]
            valid = bool(q) or (bypass and offer is not None)
            ready = len(q) < limit or (replace and pins[f'take_{k}'])
            data = q[0] if q else offer if valid else 0
            seen.update({f'room_{k}': int(ready), f'valid_{k}': int(valid), f'data_{k}': data})
        return seen

    def tick(*, issue, take, reset=False):
        pins = dict(rst=int(reset))
        for i, k in enumerate(rules):
            if reset:
                sources[k] = None
            elif sources[k] is None and issue():
                # Duplicate destinations and numbers on successive issues.
                serial = counts[k]['offered']
                priority = (serial + i) % 4 if upgrade else 0
                pair = serial // 2
                sources[k] = ((priority << 11) | (((pair + i + 1) % 8) << 8)
                              | ((pair * 73 + i * 17 + 5) % 256))
                counts[k]['offered'] += 1
            label = sources[k]
            pins[f'offer_{k}'] = int(label is not None)
            pins[f'label_{k}'] = label if label is not None else (1 << width) - 1
            pins[f'take_{k}'] = int(take())
        before = observe(pins)
        row = dict(inputs=pins)
        if rows:
            row['before'] = before
        for k, (limit, bypass, replace) in rules.items():
            q, tally = queues[k], counts[k]
            if reset:
                tally['cancelled'] += len(q)
                q.clear()
                continue
            full, empty = len(q) == limit, not q
            consume = pins[f'take_{k}'] and before[f'valid_{k}']
            accept = pins[f'offer_{k}'] and before[f'room_{k}']
            tally['full'] += full
            tally['stalled'] += int(pins[f'offer_{k}'] and not accept)
            if accept:
                tally['accepted'] += 1
                q.append(sources[k])
            if consume:
                tally['delivered'] += 1
                if full and pins[f'offer_{k}']:
                    tally['pop_full'] += 1
                    tally['replacement'] += int(accept)
                tally['direct'] += int(empty)
                assert q.popleft() == before[f'data_{k}']
            assert len(q) <= limit
            assert tally['accepted'] == tally['delivered'] + tally['cancelled'] + len(q)
        rows.append(dict(row, expect=observe(pins)))
        for k in rules:
            if before[f'room_{k}']:
                sources[k] = None

    tick(issue=lambda: False, take=lambda: False, reset=True)
    # Immediate handoff, stall until every queue is full, change readiness.
    for stage in (True, False, True, False):
        for _ in range(depth + 4):
            tick(issue=lambda: True, take=lambda: stage)
    tick(issue=lambda: False, take=lambda: False, reset=True)
    for i in range(41 if public else 451):
        tick(issue=lambda: rng.randrange(5) < 4, take=lambda: rng.randrange(7) < 4,
             reset=i in (117, 236, 355))
    for _ in range(depth + 4):
        tick(issue=lambda: False, take=lambda: True)
    for k, (limit, bypass, replace) in rules.items():
        tally = counts[k]
        assert not queues[k] and sources[k] is None
        assert tally['cancelled'] >= limit and tally['stalled'] and tally['pop_full']
        assert tally['replacement'] == (tally['pop_full'] if replace else 0)
        assert bool(tally['direct']) == bypass
    return rows, counts
