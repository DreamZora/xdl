"""Use issue order and signed arithmetic, not a ring or a wrapping accumulator."""
from collections import Counter
from pathlib import Path
from random import Random

from experiments.stage78lang import require, word
from experiments.stage92.delay import Case


def case(w, d):
    tag_bits = max(1, (d - 1).bit_length())
    inputs = dict(clk=1, rst=1, req=1, ret=1, addr=tag_bits, value=w, take=1)
    outputs = dict(ready=1, tag=tag_bits, can_return=1, bad=1, valid=1, result=w,
                   done=tag_bits, available=d.bit_length(), outstanding=d.bit_length(), filtered=w)
    rows, counts = [], Counter()
    # Entries ordered by absolute issue number. None is a missing response,
    # distinct from a completed sample of zero.
    jobs = {}
    epoch = level = 0
    half = 1 << (w - 1)

    def tag(serial):
        return (serial - epoch) % d

    def pending():
        return [k for k, v in jobs.items() if v is None]

    def cycle(req=0, addr=None, sample=0, take=0, rst=0):
        nonlocal epoch, level
        pins = dict(rst=rst, req=req, ret=int(addr is not None), addr=addr or 0,
                    value=sample % (2 * half), take=take)

        def observe(clk):
            first = next(iter(jobs), None)
            valid = first is not None and jobs[first] is not None
            pop = valid and take
            slots = d - len(jobs)
            waiting = pending()
            worker = next((k for k in waiting if tag(k) == pins['addr']), None)
            signals = dict(ready=int(slots > 0 or pop), tag=tag(counts['issued']),
                           can_return=int(worker is not None), bad=int(pins['ret'] and worker is None),
                           valid=int(valid), result=jobs[first] if valid else 0,
                           done=tag(first) if valid else 0, available=slots,
                           outstanding=len(waiting), filtered=level)
            observed = {k: word(signals[k], bits) if rows else 'x' * bits
                        for k, bits in outputs.items()}
            rows.append((dict(clk=clk, **pins), observed))
            return first, pop, worker

        first, pop, worker = observe(0)
        if rst:
            epoch = counts['issued']
            counts['cancelled'] += len(jobs)
            counts['cancelled_pending'] += len(pending())
            jobs.clear()
            level = 0
        else:
            full = len(jobs) == d
            if pop:
                item = jobs.pop(first)
                level = (level + item) // 2
                counts['delivered'] += 1
                counts['negative'] += int(item < 0)
            elif first is not None and jobs[first] is not None:
                counts['stalled'] += 1
            if addr is not None:
                if worker is None:
                    counts['rejected'] += 1
                else:
                    counts['reversed'] += int(worker != pending()[0])
                    counts['answered'] += 1
                    jobs[worker] = sample
            if req and len(jobs) < d:
                jobs[counts['issued']] = None
                counts['issued'] += 1
                counts['replace'] += int(full)
        observe(1)

    # Complete a full batch in reverse order. Duplicate a reply, stall the
    # consumer and recycle each retired tag on the very edge it retires.
    cycle(1, 0, -half, 1, 1)
    for _ in range(d):
        cycle(1)
    for k in reversed(range(d)):
        cycle(1, k, half - 1 if k % 2 else -half)
    cycle(1, 0, 0)
    for _ in range(d):
        cycle(1, take=1)
    cycle(addr=0, sample=-1)
    cycle(1, 0, 0, 1, 1)

    rng = Random(148)
    for i in range(200):
        waiting = pending()
        if waiting and i % 4:
            addr = tag(rng.choice(waiting))
        elif i % 3:
            addr = rng.randrange(1 << tag_bits)
        else:
            addr = None
        cycle(rng.randrange(2), addr, rng.randrange(-half, half), rng.randrange(2), int(i in (80, 160)))

    while jobs:
        waiting = pending()
        cycle(addr=tag(waiting[-1]) if waiting else None, sample=-1, take=1)
    require(counts['issued'] == counts['delivered'] + counts['cancelled'], counts)
    require(counts['issued'] == counts['answered'] + counts['cancelled_pending'], counts)
    require(counts['replace'] >= d and counts['negative'] and counts['stalled']
            and counts['rejected'] and (d == 1 or counts['reversed']), counts)
    return Case(f'audio-{w}-{d}', 'audio', Path(__file__).with_suffix('.xdl').read_text(),
                inputs, outputs, dict(W=w, D=d), rows, dict(counts))
