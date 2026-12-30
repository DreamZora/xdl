"""Drive the switch by its past accepted transactions, not design internals."""
from collections import Counter
from random import Random


def pins(w, cw):
    inputs = dict(clk=1, rst=1)
    for src in 'abc':
        inputs.update({'v'+src: 1, 'd'+src: 2, 'p'+src: w})
    outputs = dict(accepted=3)
    for dst in 'nes':
        inputs['pop_'+dst] = 1
        outputs['who_'+dst] = 3
        outputs['word_'+dst] = w
    outputs.update({'count_'+k: cw for k in 'abc'})
    return inputs, outputs


def public_traffic(task):
    yield 1, (None, None, None), 0
    if task == 'fix':
        # Keep requests from other sources alive during the burst.
        yield 0, ((0, 10), (1, 20), (2, 30)), 0
        yield 0, ((1, 11), None, (0, 31)), 2
        yield 0, ((2, 12), (1, 21), (0, 31)), 4
        yield 0, (None, (1, 21), (0, 31)), 7
    else:
        yield 0, ((1, 1), (1, 130), (1, 131)), 0
        b = None if task == 'feature' else (1, 130)
        a = (1, 1) if task == 'feature' else None
        yield 0, (a, b, (1, 131)), 5
        yield 0, (a, b, (1, 131)), 2
        yield 0, (a, None, None if task == 'feature' else (1, 131)), 2
    yield 0, ((2, 255), (0, 0), (1, 128)), 7
    yield 0, (None, None, None), 0
    yield 0, (None, None, None), 7


def sequence(w):
    """Every request holds its data and address until granted or flushed."""
    rng = Random(16531 + w)
    mask = (1 << w) - 1
    accepted = yield 1, (None, None, None), 0
    for src in range(3):
        for d in range(3):
            sender = [None] * 3
            sender[src] = (d, (3*src + d) & mask)
            accepted = yield 0, sender, 0
        accepted = yield 0, (None, None, None), 7
    # All priorities, rotating tie-breaks, adversarial off-destination flags.
    for dst in range(3):
        for pattern in range(8):
            pending = [(dst, (pattern >> i & 1) * mask) for i in range(3)]
            for pop in (7, 0, 7, 7):
                accepted = yield 0, pending, pop
                pending = [None if accepted >> i & 1 else pending[i] for i in range(3)]
    pending = [None] * 3
    for step in range(384):
        rst = int(step in (55, 172, 299))
        for i in range(3):
            if pending[i] is None or accepted >> i & 1:
                # Public and hidden traffic need not use the same make-up.
                if rng.randrange(5):
                    pending[i] = (rng.randrange(3), rng.getrandbits(w))
                else:
                    pending[i] = None
        accepted = yield rst, pending, rng.randrange(8)
        if rst:
            pending = [None] * 3
    for _ in range(4):
        pending = [None if accepted >> i & 1 else pending[i] for i in range(3)]
        accepted = yield 0, pending, 7
    # Out of range destination codes cannot steal a grant. End with reset.
    yield 0, [(3, mask)] * 3, 7
    yield 1, (None, None, None), 7


def model(task, w, cw, *, public=False, lost_pair=False):
    """Independent winner search and unbounded per-sender delivery counts."""
    rows, stats = [], Counter()
    slots = [None] * 3
    order = [list(range(3)) for _ in slots]
    delivered = [0, 0, 0]
    sequence_rows = public_traffic(task) if public else sequence(w)

    def observe():
        wins = {}
        p = {'accepted': 0}
        for d, letter in enumerate('nes'):
            prev = slots[d]
            p['who_'+letter] = 1 << prev[0] if prev else 0
            p['word_'+letter] = prev[1] if prev else 0
            if prev and not (pop >> d & 1):
                continue
            choices = [s for s in order[d] if senders[s] and senders[s][0] == d]
            if not choices:
                continue
            if task == 'feature' and d == 1:
                urgent = [s for s in choices if senders[s][1] >= 1 << (w-1)]
                if urgent:
                    choices = urgent
            wins[d] = choices[0]
            p['accepted'] |= 1 << choices[0]
        p.update({'count_'+src: delivered[i] % (1 << cw) for i, src in enumerate('abc')})
        return p, wins

    stimulus = next(sequence_rows)
    while True:
        rst, senders, pop = stimulus
        inputs = {'rst': rst}
        for i, src in enumerate('abc'):
            d, val = senders[i] or (0, 0)
            inputs.update({'v'+src: int(senders[i] is not None), 'd'+src: d, 'p'+src: val})
        inputs.update({'pop_'+dst: pop >> d & 1 for d, dst in enumerate('nes')})
        before, winners = observe()
        if rst:
            stats['cancel'] += sum(slot is not None for slot in slots)
            slots = [None] * 3
            delivered = [0, 0, 0]
            order = [list(range(3)) for _ in slots]
        else:
            receipts = Counter()
            for d, item in enumerate(slots):
                if item and pop >> d & 1:
                    stats['deliver'] += 1
                    receipts[item[0]] += 1
                    slots[d] = None
                    stats['replace'] += d in winners
                elif item:
                    stats['stall'] += 1
            stats['triple'] += 3 in receipts.values()
            for src, count in receipts.items():
                # The seeded bug merges simultaneous North and East receipts.
                missed = lost_pair and pop & 3 == 3 and before['who_n'] == before['who_e'] == (1 << src)
                delivered[src] += count - missed
            for d, s in winners.items():
                assert slots[d] is None
                slots[d] = (s, senders[s][1])
                order[d] = [(s+k) % 3 for k in (1, 2, 3)]
                stats['admit'] += 1
        after, _ = observe()
        row = dict(inputs=inputs, expect=after)
        if rows:
            row['before'] = before
        rows.append(row)
        try:
            stimulus = sequence_rows.send(before['accepted'])
        except StopIteration:
            break
    assert not any(slots)
    assert stats['deliver'] + stats['cancel'] == stats['admit']
    return rows, dict(stats)
