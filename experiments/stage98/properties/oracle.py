"""Public admission contract. The oracle consumes only inputs."""


def expected(drives):
    pending, last, order = [], 0, (0, 1)
    rows = []
    for pins in drives:
        def observe():
            can_fill = not pending or pins["ro"]
            hit = next((1 << i for i in order if pins["req"] & (1 << i)), 0)
            return dict(grant=hit if can_fill else 0, vo=int(bool(pending)), dout=last)

        row = dict(inputs=pins)
        if rows:
            row["before"] = observe()
        if pins["rst"]:
            pending.clear()
            last, order = 0, (0, 1)
        else:
            if pending and pins["ro"]:
                pending.pop()
            grant = row["before"]["grant"]
            if grant:
                lane = grant.bit_length() - 1
                last = pins[("a", "b")[lane]]
                pending.append(last)
                order = (1 - lane, lane)
        assert len(pending) <= 1
        row["expect"] = observe()
        rows.append(row)
    return rows


def stimuli():
    """Each prefix has a separate purpose, followed by a long arbitrary-input replay."""
    from random import Random

    directed = [
        (1, 0, 0, 0, 0),  # cold start
        (0, 3, 1, 6, 0),  # first tie: accept a
        (0, 3, 4, 2, 0),  # full: keep data and priority
        (0, 3, 7, 3, 1),  # deliver a and admit b
        (0, 0, 0, 0, 1),  # drain
        (0, 0, 0, 0, 1),  # must not deliver again
        (0, 1, 5, 2, 1),
        (0, 0, 3, 6, 0),
        (1, 3, 6, 3, 1),  # reset cancels even with ro and competing requests
        (0, 3, 2, 6, 1),
        (0, 0, 0, 0, 1),
    ]
    keys = ("rst", "req", "a", "b", "ro")
    for values in directed:
        yield dict(zip(keys, values, strict=True))
    rng = Random(98)
    for i in range(1024):
        yield dict(rst=int(i % 57 == 0), req=rng.randrange(4), a=rng.randrange(8),
                   b=rng.randrange(8), ro=rng.randrange(2))
    yield dict(rst=0, req=0, a=0, b=0, ro=1)
