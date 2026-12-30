"""Independently queue accepted bytes and packet ends; schedule the handshakes."""
from collections import Counter, deque
from random import Random


def pack(part):
    return int.from_bytes(bytes(part), 'little')


def prefix(n):
    return (1 << n) - 1


def plain_ready(pins, pending, sending):
    # Reserve room for a complete input. No next packet before the tail leaves.
    return len(pending) - sending <= pins['O'] and not any(end for _, end in list(pending)[sending:])


def shipment(i, o, *, summary=False, public=False, ready=plain_ready):
    counts = Counter()
    params = dict(I=i, O=o)
    rows = []
    pending = deque()
    packet = []
    amount = 0

    def outputs(pins):
        # Never append the next packet to a partial output.
        marks = list(pending)[:o]
        end = next((k for k, (_, final) in enumerate(marks, 1) if final), 0)
        length = end or (o if len(marks) == o else 0)
        data = [v for v, _ in marks[:length]]
        send = length if pins['ro'] else 0
        room = ready(params, pending, send)
        return dict(ri=int(room), vo=int(bool(length)), items=pack(data),
                    present=prefix(length), end_box=int(bool(end)), amount=amount)

    def tick(part=(), final=False, take=True, reset=False):
        nonlocal amount
        payload = list(part) + [0xaf] * (i - len(part))
        pins = dict(rst=int(reset), vi=int(bool(part)), di=pack(payload), keep=prefix(len(part)),
                    finish=int(final), ro=int(take))
        before = outputs(pins)
        push = before['ri'] and part and not reset
        pop = before['vo'] and take and not reset
        row = dict(inputs=pins)
        if rows:
            row['before'] = before
        if reset:
            counts['cancelled'] += len(pending)
            pending.clear()
            packet.clear()
            amount = 0
        else:
            counts['blocked_in'] += int(bool(part) and not before['ri'])
            counts['blocked_out'] += int(before['vo'] and not take)
            counts['both'] += int(bool(push) and pop)
            if pop:
                for _ in range(before['present'].bit_count()):
                    value, tail = pending.popleft()
                    counts['valid_zero'] += int(value == 0)
                    counts['delivered'] += 1
                    packet.append(value)
                if tail:
                    counts['short_tail'] += int(before['present'] != prefix(o))
                    counts['completed'] += 1
                    # Baseline counts all items. The edit counts only tags with bit 3 clear.
                    amount = sum(not summary or not (x & 8) for x in packet) % 256
                    packet.clear()
            if push:
                counts['accepted'] += len(part)
                pending.extend((v, final and k + 1 == len(part)) for k, v in enumerate(part))
        if counts['accepted'] != counts['cancelled'] + counts['delivered'] + len(pending):
            raise AssertionError(counts)
        after = outputs(pins)
        if not reset and before['vo'] and not take:
            for key in ('items', 'present', 'end_box', 'vo'):
                if after[key] != before[key]:
                    raise AssertionError((key, before, after))
        rows.append(row | dict(expect=after))
        return bool(push)

    tick(reset=True)
    # Cancel a partially dispatched long packet, including a stalled head.
    for k in range(12):
        tick([0x88] * i, take=k in (3, 4))
    tick([0x88] * i, take=True, reset=True)

    rng = Random(42999 if public else 52539)
    sizes = [1, o, i, i + o, 3 * i + 1, 2 * i * o] if public else (
        [1, 2, 3, 5, 7, 9, 12, 13, 17, 25, 533] +
        [rng.randrange(1, 19) for _ in range(46)])
    frames = deque()
    for k, size in enumerate(sizes):
        origin = (k % 2) << 7
        data = [origin | (rng.randrange(128) if j % 4 else 0) for j in range(size)]
        if k == 10:
            data = [0, 8, 1, 1] * (size // 4) + [0] * (size % 4)
        for base in range(0, size, i):
            frames.append((data[base:base+i], base + i >= size))
    offer = None
    for k in range(5000):
        steady = k < 45
        # Draw once per cycle even when an offer is still pending. Otherwise
        # a change in DUT capacity also changes the downstream stall calendar.
        issue = steady or rng.randrange(9) != 1
        if not offer and frames and issue:
            offer = frames.popleft()
        take = steady or rng.randrange(5) != 0
        if not steady and 2 <= k % 47 <= 11:
            take = False
        if tick(*(offer or ((), False)), take=take):
            offer = None
        if not frames and not pending and not offer:
            break
    else:
        raise AssertionError('failed to drain')
    tick()
    if packet or counts['completed'] != len(sizes):
        raise AssertionError(counts)
    for key in ('cancelled', 'both', 'valid_zero', 'short_tail', 'blocked_in', 'blocked_out'):
        if not counts[key]:
            raise AssertionError(key)
    return rows, counts


def typed_ready(pins, pending, sending):
    # A repack of width I -> O has I + O - 1 cells and reserves I cells.
    return len(pending) - sending < pins['O'] and not any(end for _, end in list(pending)[sending:])


def common_calendar(i, o):
    left, _ = shipment(i, o)
    right, _ = shipment(i, o, ready=typed_ready)
    # Last observation only checks drained outputs.
    for cycle, (a, b) in enumerate(zip(left[:-1], right[:-1]), 1):
        if a['inputs']['ro'] != b['inputs']['ro']:
            raise AssertionError(('ready calendar', cycle, i, o))
