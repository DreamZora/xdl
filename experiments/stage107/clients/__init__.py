"""Public clients: sensor failover and independent two-engine command queues."""

from itertools import product


def sensor(bits=4):
    for a, b, prefer in product(range(1 << bits), range(1 << bits), range(2)):
        # The low bit is an alarm. Choose in priority order, then check health.
        first, other = (b, a) if prefer else (a, b)
        word = other if first % 2 and other % 2 == 0 else first
        good = int(word % 2 == 0)
        yield dict(inputs=dict(primary=a, spare=b, prefer_spare=prefer),
                   expect=dict(reading=word, usable=good, level=good * (word // 2)))


def commands():
    # Enumerate all 21 queue contents, including unassigned Opcode code 3.
    states = [q for n in range(3) for q in product(range(4), repeat=n)]
    for a, b in zip(states, reversed(states)):
        for cmd, take in product((None, 0, 1, 2, 3), range(2)):
            yield 1, None, 0, None, 0
            for idx in range(2):
                yield 0, a[idx] if idx < len(a) else None, 0, b[idx] if idx < len(b) else None, 0
            other = None if cmd is None else 3 - cmd
            yield 0, cmd, take, other, 1 - take
            # Retry any blocked request without changing its data, then drain.
            yield 0, cmd if len(a) == 2 and not take else None, 1, other if len(b) == 2 and take else None, 1
            yield 0, None, 1, None, 1
            yield 0, None, 1, None, 1
        # Cancel pending commands, even when both engines are ready.
        yield 0, 3, 0, 2, 0
        yield 0, 1, 0, None, 0
        yield 1, 0, 1, 3, 1


def observe(queues, pins):
    out = {}
    for side, queue in queues.items():
        take = pins['take_' + side]
        head = queue[0] if queue else 0
        issue = bool(queue) and take
        out['ready_' + side] = int(len(queue) < 2 or take)
        out['pending_' + side] = int(bool(queue))
        out['code_' + side] = head
        out['count_' + side] = len(queue)
        out['run_' + side] = int(issue and head == 2)
        out['error_' + side] = int(issue and head == 3)
    return out


def dispatch():
    queues = {'a': [], 'b': []}
    for index, (rst, a, take_a, b, take_b) in enumerate(commands()):
        pins = dict(rst=rst, valid_a=int(a is not None), cmd_a=a or 0, take_a=take_a,
                    valid_b=int(b is not None), cmd_b=b or 0, take_b=take_b)
        before = observe(queues, pins)
        for side, queue in queues.items():
            if rst:
                queue.clear()
                continue
            if queue and pins['take_' + side]:
                queue.pop(0)
            if pins['valid_' + side] and len(queue) < 2:
                queue.append(pins['cmd_' + side])
        row = dict(inputs=pins, expect=observe(queues, pins))
        if index:
            row['before'] = before
        yield row


def cases():
    yield ('sensor', 'choose_sample', dict(primary=4, spare=4, prefer_spare=1),
           dict(reading=4, usable=1, level=3), list(sensor()))
    inputs = dict(clk=1, rst=1, valid_a=1, cmd_a=2, take_a=1, valid_b=1, cmd_b=2, take_b=1)
    outputs = dict(ready_a=1, pending_a=1, code_a=2, count_a=2, run_a=1, error_a=1,
                   ready_b=1, pending_b=1, code_b=2, count_b=2, run_b=1, error_b=1)
    yield 'dispatch', 'buffer_opcode', inputs, outputs, list(dispatch())
