"""Visible queue state only. No addresses, occupancy counter or RAM model."""
from itertools import product
from random import Random

from experiments.stage91.flow import RESET, workload, reference

SLOTS = {"stored": "XStored", "skid": "XSkid", "cut_ready": "XCutReady"}
QUEUES = ("fifo", "sync_fifo")


def configurations():
    for kind in SLOTS:
        for width in (1, 8, 17, 65):
            yield kind, width, None
    for kind in QUEUES:
        for pair in ((1, 1), (1, 2), (1, 3), (8, 1), (8, 2), (8, 3), (17, 3), (65, 5)):
            yield kind, *pair


def drives(kind, width, depth):
    if width == 1:
        if kind in SLOTS:
            yield from workload(width, SLOTS[kind])
            return
        for length in range(depth + 1):
            for contents in product(range(2), repeat=length):
                for transition in product(range(2), repeat=4):
                    yield RESET
                    for bit in contents:
                        yield (0, 1, bit, 0)
                    yield transition
                    for _ in range(depth):
                        yield (0, 0, 0, 1)
        return
    # The same eleven-clock selection example, without changing the payload.
    yield from workload(8, "XStored")
    rng = Random(93)
    for _ in range(5):
        # Queue probes intentionally drive every word even while blocked:
        # a rejected request must never enter, even from a faulty source.
        for i in range(80):
            valid = int(i < 25 or rng.randrange(4) > 0)
            sink = int(10 <= i < 25 or (i >= 25 and rng.randrange(3) == 0))
            yield (0, valid, rng.getrandbits(width), sink)
        yield (1, 1, 1 << (width - 1), 1)
    for i in range(width):
        yield (0, 1, 1 << i, 1)
    for _ in range((depth or 2) + 1):
        yield (0, 0, 0, 1)


def oracle(kind, depth, sequence):
    if kind in SLOTS:
        return reference(SLOTS[kind], sequence)
    assert kind in QUEUES
    pending, rows = [], []

    def pins():
        return dict(ready_in=int(len(pending) < depth or ready),
                    valid_out=int(bool(pending)), data_out=pending[0] if pending else 0,
                    used=len(pending))

    for rst, valid, word, ready in sequence:
        row = dict(inputs=dict(rst=rst, valid_in=valid, data_in=word, ready_out=ready))
        if rows:
            row["before"] = pins()
        if rst:
            pending.clear()
        else:
            if ready and pending:
                pending.pop(0)
            if valid and len(pending) < depth:
                pending.append(word)
        row["expect"] = pins()
        rows.append(row)
    return rows


def cases():
    for kind, width, depth in configurations():
        rows = oracle(kind, depth, drives(kind, width, depth))
        yield kind, width, depth, rows


if __name__ == "__main__":
    total = 0
    for kind, w, d, rows in cases():
        total += len(rows)
        if w == 8:
            if kind in SLOTS:
                expected = {"stored": (0, 165), "skid": (1, 0), "cut_ready": (0, 0)}
                assert (rows[1]["before"]["valid_out"], rows[2]["expect"]["data_out"]) == expected[kind]
            else:
                assert rows[1]["before"]["valid_out"] == 0 and rows[1]["expect"]["used"] == 1
                assert rows[2]["before"]["data_out"] == 165 and rows[2]["expect"]["used"] == 0
                assert any(r.get("before", {}).get("used") == d and r["inputs"]["ready_out"] and
                           not r["inputs"]["rst"] and r["expect"]["used"] == d for r in rows)
    print(f"{total} rising edges")
