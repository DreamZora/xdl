"""Independent rotating view of an eight-row cache, bit 0 stored at index 0."""
from collections import Counter, deque
from random import Random


def ports(width):
    return (dict(edit_clk=1, edit_reset=1, play_clk=1, play_n=1, save=1, slot=3,
                 mark=width, mask=width, fetch=1, offset=3, stride=3),
            dict(head=3, q=width))


def vectors(width):
    rng = Random(132811 + width)
    full = (1 << width) - 1
    rows = []
    inputs = dict.fromkeys(ports(width)[0], 0)
    inputs.update(play_clk=1, edit_reset=1)
    counts = Counter()
    view = deque(range(8))
    table = [['x'] * width for _ in view]
    head = 'xxx'
    q = 'x' * width

    def sample():
        rows.append((inputs.copy(), dict(head=head, q=q)))

    def edge(clocks, **changes):
        nonlocal q, head, view
        inputs.update(edit_clk=0, play_clk=1, edit_reset=0, play_n=1, save=1,
                      slot=rng.randrange(8), mark=rng.getrandbits(width), mask=full,
                      offset=rng.randrange(8), stride=rng.randrange(8), fetch=1)
        inputs.update(changes)
        sample()
        w, r = 'w' in clocks, 'r' in clocks
        if not w and inputs['save']:
            counts['edit_paused'] += 1
        if not r and inputs['fetch']:
            counts['play_paused'] += 1
        write = w and not inputs['edit_reset'] and inputs['save'] and inputs['mask']
        read = r and inputs['play_n'] and inputs['fetch']
        target = view[inputs['offset']]
        loc = inputs['slot']
        if write and read and loc == target:
            raise ValueError(('unexpected collision', len(rows), inputs))
        counts['simultaneous_edges'] += int(w and r)
        counts['concurrent_access'] += int(bool(write and read))
        if write:
            counts['writes'] += 1
            counts['partial'] += int(write != full)
            for i in range(width):
                if write & (1 << i):
                    table[loc][i] = str((inputs['mark'] >> i) & 1)
        if r and not inputs['play_n']:
            view = deque(range(8))
            q = '0' * width
            counts['read_reset_writes'] += int(bool(write))
        elif read:
            counts['reads'] += 1
            counts['write_reset_reads'] += int(w and inputs['edit_reset'])
            q = ''.join(reversed(table[target]))
            view.rotate(-inputs['stride'])
        elif r:
            counts['hold'] += 1
        if r:
            head = format(view[0], '03b')
        inputs.update(edit_clk=int(w), play_clk=int(not r))
        sample()

    sample()
    edge('wr', play_n=0, edit_reset=1)
    # Index of the directed simultaneous access. The unmodified write has no lanes.
    collision = len(rows) + 1
    edge('wr', offset=0, slot=0, stride=1, mask=0)
    edge('w', slot=3, mask=5, mark=1)
    edge('r', offset=2, stride=7)
    edge('wr', slot=1, offset=1, play_n=0)
    for i in range(8):
        edge('w', slot=i, mark=i * 41 + 2)
    edge('wr', offset=1, slot=1, edit_reset=1, stride=6)
    edge('wr', offset=3, slot=1, fetch=0, stride=5)
    edge('r', offset=2, stride=4)
    for i in range(257):
        k = rng.randrange(8)
        # Draw absolute write slots only from rows not being played.
        allowed = sorted(set(view) - {view[k]})
        edge(rng.choice(('wr', 'wr', 'r', 'w', '')), slot=rng.choice(allowed),
             mask=rng.getrandbits(width), offset=k, fetch=int(i % 13 != 1),
             save=int(i % 7 != 0), play_n=int(i % 31 != 18), edit_reset=int(i % 29 == 6))
    edge('r', play_n=0)
    for i in range(8):
        edge('r', stride=1, offset=0)
    counts['x_observations'] = sum('x' in p['q'] for _, p in rows)
    counts['partly_known'] = sum('x' in p['q'] and set(p['q']) != {'x'} for _, p in rows)
    if min(counts.values()) == 0:
        raise ValueError(counts)
    return rows, collision, counts
