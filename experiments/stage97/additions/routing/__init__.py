"""List- and transaction-based reference models for the two calling projects."""
from collections import Counter, deque
from random import Random

from experiments.stage13.cases import Case
from experiments.stage78lang import require


def pack(values, width):
    return sum(v << (i * width) for i, v in enumerate(values))


def collector(n, w, policy, pair=False):
    rng = Random(9700 + n + w)
    pending = [None] * n
    cursor, blocked = 0, None
    rows, run, counts = [], [], Counter()

    def select():
        if not online:
            return None
        if blocked is not None:
            require(pending[blocked] is not None, "withdrawn source")
            return blocked
        for offset in range(n):
            index = (cursor + offset) % n
            if pending[index] is not None:
                return index

    def output(index):
        bit = 0 if index is None else 1 << index
        return dict(winner=bit, offered=int(bool(bit)), taken=ready * bit,
                    payload=pending[index] if bit else 0)

    full = (1 << n) - 1
    for t in range(256 + n):
        rst = int(t in (0, 8, 133))
        online = int(not rst and t not in (4, 90))
        ready = int(t >= 256 or (10 <= t < 10 + 4 * n) or
                    (t not in (1, 2, 3, 7) and rng.randrange(4) > 0))
        if t == 1:
            arrivals = 1 << (n - 1)
        elif 2 <= t <= 10 + 4 * n:
            arrivals = full
        elif 10 + 4 * n < t < 256:
            arrivals = rng.getrandbits(n) & rng.getrandbits(n)
        else:
            arrivals = 0
        for i in range(n):
            if pending[i] is None and arrivals & (1 << i):
                pending[i] = rng.getrandbits(w)
        pins = dict(rst=rst, online=online, ready=ready,
                    requests=pack((int(v is not None) for v in pending), 1),
                    words=pack((v or 0 for v in pending), w))
        selected = select()
        before = output(selected)
        if rst:
            cursor, blocked = 0, None
            counts["cancelled"] += sum(x is not None for x in pending)
        elif selected is not None:
            if ready:
                cursor = (selected + 1) % n if policy == 2 else 0
                blocked = None
                counts["delivered"] += 1
                if 10 <= t < 10 + 4 * n:
                    run.append(selected)
            else:
                blocked = selected
                counts["stalled"] += 1
        rows.append((pins, output(select()), before))
        if rst:
            pending = [None] * n
        elif selected is not None and ready:
            pending[selected] = None
    require(all(x is None for x in pending) and min(counts.values()) > 0, (pending, counts))
    expected = [0] * len(run) if policy == 1 else [(run[0] + i) % n for i in range(4 * n)]
    require(run == expected and len(run) == 4 * n, run)
    name, params = ("pair", dict(W=w)) if pair else ("collector", dict(N=n, W=w, P=policy))
    ins = dict(clk=1, rst=1, online=1, requests=n, words=n*w, ready=1)
    outs = dict(winner=n, offered=1, taken=n, payload=w)
    return Case(name, params, ins, outs, rows, 1 if pair else n), dict(counts, all_request=run)


def measurement(n, m, w, k, b, q, rng, i):
    high, last = (1 << w) - 1, (1 << b) - 1
    if i < 5:
        samples, indices, target = (
            ([high] * n, [0] * m, 0),
            ([0] * n, [n-1] * m, last),
            ([0] * n, [(1 << k)-1] * m, 0),
            ([0] * (n-1) + [1], [0] * (m-1) + [n-1], 1),
            ([high] * n, [n-1] * m, high * m),
        )[i]
    else:
        samples = [rng.getrandbits(w) for _ in range(n)]
        indices = [rng.getrandbits(k) for _ in range(m)]
        target = rng.getrandbits(b)
    value = sum(samples[j] for j in indices if j < n) - target
    limit = 1 << (q-1)
    bounded = max(-limit, min(limit-1, value))
    pins = dict(words=pack(samples, w), indices=pack(indices, k), target=target)
    frame = dict(hits=pack((int(j < n) for j in indices), 1), below=int(value < 0),
                 clipped=int(value != bounded), delta=bounded % (1 << q))
    return pins, frame


def window(n, m, w, q, s):
    rng = Random(9750 + n + m)
    k, b = max(1, (n-1).bit_length()), w + max(1, (m-1).bit_length())
    ins = dict(clk=1, rst=1, flush=1, stop=s, words=n*w, indices=m*k,
               target=b, send_data=1, take_data=1)
    outs = dict(space=1, valid=1, hits=m, below=1, clipped=1, delta=q)
    params = dict(N=n, M=m, W=w, Q=q, S=s)
    zeros = dict(hits=0, below=0, clipped=0, delta=0)
    # Track identities, not just payload. A net-zero count could hide a duplicate.
    path, queue = [None] * s, deque()
    rows, counts = [], Counter()
    offer = None

    def move():
        future = path.copy()
        if take:
            future[-1] = None
        for j in range(s-1, 0, -1):
            if future[j] is None and not stop & (1 << j):
                future[j], future[j-1] = future[j-1], None
        space = future[0] is None and not flush and not stop & 1
        head = path[-1]
        outputs = dict(space=int(space), valid=int(head is not None and not flush),
                       **(head[1] if head is not None else zeros))
        return outputs, future

    for t in range(260 + 2*s):
        rst, flush = int(t in (0, 83, 174)), int(t in (57, 174, 214))
        if 10 <= t < 10 + s:
            stop = 1 << (t - 10)
        elif 10 + s <= t < 256:
            stop = rng.getrandbits(s) & rng.getrandbits(s)
        else:
            stop = 0
        take = int(t < 10 or t >= 256 or rng.randrange(4) > 0)
        if offer is None and 0 < t < 256 and (t < 20 or rng.randrange(5)):
            pins, frame = measurement(n, m, w, k, b, q, rng, counts["generated"])
            offer = (counts["generated"], frame)
            counts["generated"] += 1
        row = dict(rst=rst, flush=flush, stop=stop, send_data=int(offer is not None),
                   take_data=take, **(pins if offer else dict(words=0, indices=0, target=0)))
        before, future = move()
        if rst or flush:
            counts["reset" if rst else "flushed"] += len(queue)
            path, offer = [None] * s, None
            queue.clear()
        else:
            pop = bool(take and before["valid"])
            if pop:
                require(queue.popleft() == path[-1], ("wrong delivery", t))
                counts["delivered"] += 1
            if offer is not None and before["space"]:
                counts["accepted"] += 1
                counts["simultaneous"] += int(pop)
                counts["clipped"] += frame["clipped"]
                counts["miss"] += int(frame["hits"] != (1 << m) - 1)
                queue.append(offer)
                future[0], offer = offer, None
            path = future
        require([x for x in reversed(path) if x is not None] == list(queue), t)
        rows.append((row, move()[0], before))
    require(not queue and not offer and counts["delivered"] and counts["simultaneous"], counts)
    require(counts["accepted"] == counts["reset"] + counts["flushed"] + counts["delivered"], counts)
    return Case("window_sum", params, ins, outs, rows, s * (m + q + 3)), dict(counts)
