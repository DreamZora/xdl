"""Replay bus commits using a service order and a table of mathematical sums."""
from collections import Counter
from random import Random
import json

SIZES = {'default': 3, 'irregular': 5, 'stress': 98}


def traffic(n):
    # Each tuple is (reset, allow, (A address, increment), (B address, increment)).
    yield 1, 1, (1, 1), (0, 9)
    yield 0, 0, None, (0, 9)
    yield 0, 0, (1, 3), (0, 9)
    yield 0, 1, (1, 3), (0, 9)
    yield 0, 1, (1, 3), (0, 8)
    yield 0, 1, None, (0, 8)
    yield 0, 1, (0, 2), None
    yield 0, 1, (n, 3), None
    for addr in range(n):
        yield 0, 1, (addr, addr % 15 + 1), None
    for addr in reversed(range(n)):
        yield 0, 1, None, (addr, 0)
    rng = Random(153)
    for _ in range(24):
        pair = [(rng.randrange(n + 1), rng.randrange(16)) for _ in range(2)]
        for _ in range(rng.randrange(3)):
            yield 0, 0, *pair
        yield 0, 1, *pair
        # Both requesters keep their offered values, including when blocked.
        yield 0, 1, *pair
    yield 1, 1, (1, 2), (0, 7)
    yield 0, 1, (0, 3), (1, 4)
    yield 0, 1, None, (1, 4)
    yield 0, 1, None, None


def oracle(n):
    order = [0, 1]
    counts = [0] * n
    stats = Counter()
    rows = []
    for rst, allow, a, b in traffic(n):
        pending = [a, b]
        idx_a, inc_a = a or (0, 0)
        idx_b, inc_b = b or (0, 0)
        inputs = dict(rst=rst, allow=allow, req_a=int(a is not None), req_b=int(b is not None),
                      idx_a=idx_a, idx_b=idx_b, inc_a=inc_a, inc_b=inc_b)

        def observe():
            chosen = next((i for i in order if pending[i]), None)
            # Reset is a synchronous control, not a combinational data input.
            ack = int(allow and chosen is not None)
            idx = pending[chosen][0] if ack else None
            fault = int(ack and idx >= n)
            return dict(ack=ack, owner=chosen if ack else 0, fault=fault,
                        value=counts[idx] if ack and not fault else 0)

        row = dict(inputs=inputs)
        before = observe()
        if rows:
            row['before'] = before
        if rst:
            order[:] = [0, 1]
            counts[:] = [0] * n
        elif any(pending):
            picked = next(i for i in order if pending[i])
            order.remove(picked)
            if allow:
                order.append(picked)
                stats['ack'] += 1
                addr, delta = pending[picked]
                if addr < n:
                    total = counts[addr] + delta
                    stats['wrap'] += int(total >= 16)
                    counts[addr] = total % 16
                else:
                    stats['fault'] += 1
            else:
                stats['stall'] += 1
                order.insert(0, picked)
        row['expect'] = observe()
        rows.append(row)
    return rows, dict(stats)


def text(rows):
    return ''.join(json.dumps(row, separators=(',', ':')) + '\n' for row in rows)


if __name__ == '__main__':
    for name, size in SIZES.items():
        vectors, counts = oracle(size)
        print(name, len(vectors), counts)
