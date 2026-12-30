"""Model the life of each accepted transfer instead of indexing storage cells."""
from collections import Counter, deque
from pathlib import Path
from random import Random

from experiments.stage78lang import require, word
from experiments.stage92.delay import Case

HERE = Path(__file__).parent


def case(w, d):
    tag_width = max(1, (d - 1).bit_length())
    count_width = d.bit_length()
    inputs = dict(clk=1, rst=1, req=1, ret=1, addr=tag_width, value=w, fault=1, take=1)
    outputs = dict(ready=1, tag=tag_width, can_return=1, bad=1, valid=1, result=w,
                   error=1, done=tag_width, available=count_width, outstanding=count_width)
    rows = []
    serial = 0
    order = deque()
    answers = {}
    stats = Counter()
    rng = Random(148)
    limit = (1 << w) - 1

    def waiting():
        return [ticket for ticket in order if ticket not in answers]

    def step(req=0, reply=None, take=0, value=0, fault=0, rst=0):
        nonlocal serial
        address = 0 if reply is None else reply
        pins = dict(clk=0, rst=rst, req=req, ret=int(reply is not None), addr=address,
                    value=value & limit, fault=fault, take=take)

        def offered():
            request = order[0] if order else None
            valid = request in answers
            data, flag = answers.get(request, (0, 0))
            match = any(ticket % d == address for ticket in waiting())
            return dict(ready=int(len(order) < d or (take and valid)), tag=serial % d,
                        can_return=int(match), bad=int(reply is not None and not match),
                        valid=int(valid), result=data, error=flag, done=request % d if valid else 0,
                        available=d - len(order), outstanding=len(waiting()))

        def bits(state):
            return {name: word(state[name], width) for name, width in outputs.items()}

        old = offered()
        rows.append((pins, bits(old) if rows else {name: 'x' * width for name, width in outputs.items()}))
        if rst:
            stats['cancelled'] += len(order)
            stats['cancelled_waiting'] += len(waiting())
            stats['cancelled_filled'] += len(answers)
            serial = 0
            order.clear()
            answers.clear()
        else:
            pop = old['valid'] and take
            push = req and old['ready']
            stats['stalls'] += old['valid'] and not take
            stats['denials'] += req and not push
            stats['replace'] += pop and push and len(order) == d
            if reply is not None:
                if old['can_return']:
                    pending = waiting()
                    ticket, = [t for t in pending if t % d == address]
                    stats['out_of_order'] += ticket != pending[0]
                    answers[ticket] = (pins['value'], fault)
                    stats['answered'] += 1
                else:
                    reason = ('spare' if address >= d else
                              'duplicate' if any(t % d == address for t in answers) else 'free')
                    stats[reason] += 1
            if pop:
                ticket = order.popleft()
                require(answers.pop(ticket) == (old['result'], old['error']), (ticket, old))
                stats['delivered'] += 1
                stats['errors'] += old['error']
            if push:
                require(all(ticket % d != serial % d for ticket in order), 'premature reuse')
                order.append(serial)
                serial += 1
                stats['issued'] += 1
        rows.append((dict(pins, clk=1), bits(offered())))

    step(rst=1, req=1, reply=0, take=1)
    for _ in range(d):
        step(req=1)
    for i in reversed(range(d)):
        step(req=1, reply=i, value=i + 11, fault=i % 2)
    step(req=1, reply=0, take=0, value=limit, fault=1)
    step(req=1, reply=0, take=1, value=limit)
    step(reply=0, take=1, value=limit, fault=1)
    for _ in range(d):
        step(take=1)
    # Cancel both a complete but unretired item and a pending reservation.
    step(req=1)
    step(reply=(serial - 1) % d)
    if d > 1:
        step(req=1)
    step(rst=1, req=1, take=1)
    step(reply=0)
    step(req=1)
    step(rst=1)
    for i in range(220):
        pending = waiting()
        if i % 5 == 0:
            reply = None
        elif i % 3 and pending:
            reply = rng.choice(pending) % d
        else:
            reply = rng.randrange(1 << tag_width)
        step(rng.randrange(2), reply, rng.randrange(2), rng.getrandbits(w), rng.randrange(2),
             int(i in (57, 136)))
    for _ in range(2 * d + 1):
        pending = waiting()
        step(reply=pending[0] % d if pending else None, take=1, value=limit)
    require(not order and not answers, 'failure to drain')
    require(stats['issued'] == stats['delivered'] + stats['cancelled'], stats)
    require(stats['answered'] == stats['delivered'] + stats['cancelled_filled'], stats)
    for event in ('stalls', 'denials', 'replace', 'duplicate', 'free', 'errors',
                  'cancelled_waiting', 'cancelled_filled'):
        require(stats[event] > 0, (event, stats))
    if d > 1:
        require(stats['out_of_order'] > 0, stats)
    if d < 1 << tag_width:
        require(stats['spare'] > 0, stats)
    return Case(f'readback-{w}-{d}', 'readback', (HERE / 'readback.xdl').read_text(),
                inputs, outputs, dict(W=w, D=d), rows, dict(stats))
