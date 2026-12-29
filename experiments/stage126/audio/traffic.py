"""A source FIFO and a single pending calibration compete for a signed monitor."""
from collections import Counter, deque
from random import Random

from experiments.stage78lang.replay import require


def workload(w, d, n):
    inputs = dict(clk=1, rst=1, stop=n, sample_data=w, sample_valid=1, reference_data=w,
                  reference_valid=1, meter_ready=1, record_ready=1)
    outputs = dict(sample_ready=1, reference_ready=1, meter_data=w, meter_valid=1, record_data=w,
                   record_valid=1, negative=1, used=d.bit_length())
    queues = [deque(), deque()]
    stages = [None] * n
    sinks = [None, None]
    senders = [None, None]
    turn, locked = 0, None
    rows = []
    counts = Counter()
    rng = Random(126)
    limit = 1 << w

    def step(sample=None, reference=None, *, stop=0, take=3, reset=False):
        nonlocal turn, locked
        for i, val in enumerate((sample, reference)):
            if val is not None:
                require(senders[i] is None, senders)
                senders[i] = val
        ready = [take & 1, take >> 1]
        pins = dict(rst=int(reset), stop=stop, sample_valid=int(senders[0] is not None),
                    reference_valid=int(senders[1] is not None), sample_data=(senders[0] or 0) % limit,
                    reference_data=(senders[1] or 0) % limit, meter_ready=ready[0], record_ready=ready[1])

        def observe():
            order = (turn, 1 - turn) if locked is None else (locked,)
            winner = next((i for i in order if queues[i]), None)
            free = all(sinks[i] is None or ready[i] for i in (0, 1))
            for j in reversed(range(n)):
                free = not (stop >> j & 1) and (free or stages[j] is None)
            admitted = winner if free else None
            values = dict(sample_ready=int(len(queues[0]) < d or admitted == 0),
                          reference_ready=int(not queues[1] or admitted == 1),
                          meter_data=(sinks[0] or 0) % limit, meter_valid=int(sinks[0] is not None),
                          record_data=(sinks[1] or 0) % limit, record_valid=int(sinks[1] is not None),
                          negative=int((sinks[0] or 0) < 0), used=len(queues[0]))
            return values, winner

        row = dict(inputs=pins)
        if rows:
            row["before"], winner = observe()
        if reset:
            active = sum(map(len, queues)) + n - stages.count(None)
            for i in (0, 1):
                counts[f"cancelled_{i}"] += active + (sinks[i] is not None)
                queues[i].clear()
                sinks[i] = senders[i] = None
            stages[:] = [None] * n
            turn, locked = 0, None
        else:
            for i in (0, 1):
                if ready[i] and sinks[i] is not None:
                    counts[f"delivered_{i}"] += 1
                    sinks[i] = None
            if sinks == [None, None]:
                sinks[:] = [stages[-1]] * 2
                stages[-1] = None
            for j in reversed(range(1, n)):
                if stages[j] is None and not (stop >> j & 1):
                    stages[j], stages[j-1] = stages[j-1], None
            if winner is not None:
                if stages[0] is None and not (stop & 1):
                    stages[0] = queues[winner].popleft()
                    turn, locked = 1 - winner, None
                else:
                    locked = winner
            for i, capacity in enumerate((d, 1)):
                if senders[i] is not None and len(queues[i]) < capacity:
                    counts["accepted"] += 1
                    queues[i].append(senders[i])
                    senders[i] = None
        row["expect"] = observe()[0]
        rows.append(row)

    step(reset=True)
    step(-limit // 2, limit // 2 - 1)
    step(-1, stop=1)
    for _ in range(n + 1):
        step()
    step(take=2)
    step()
    step()
    for i in range(320):
        offers = [rng.randrange(-limit // 2, limit // 2) if val is None else None for val in senders]
        step(*offers, stop=rng.randrange(1 << n) if i % 2 else 0, take=rng.randrange(4),
             reset=i in (64, 235))
    for _ in range(n + d + 6):
        step()
    for i in (0, 1):
        require(counts["accepted"] == counts[f"delivered_{i}"] + counts[f"cancelled_{i}"], counts)
    return inputs, outputs, rows, dict(counts)
