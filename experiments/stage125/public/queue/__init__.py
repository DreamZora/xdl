"""Pin oracle for one entry with separate take, cancel and backpressure."""
from collections import Counter
from pathlib import Path
from random import Random

HERE = Path(__file__).parent


def files(typed: bool):
    folder = HERE / ("typed" if typed else "plain")
    return {name: (folder / name).read_text() for name in ("queue.xum", "slot.xum")}


def case(w: int):
    inputs = dict(clk=1, rst=1, src_data=w+5, src_valid=1, dst_status=4)
    outputs = dict(src_status=4, dst_data=w+5, dst_valid=1, send_now=1, negative=1)
    traffic = Counter()
    rows = []
    pending = []
    encodings = set()
    size = 1 << w

    def word(job):
        if job is None:
            return 0
        origin, op, delta = job
        return (origin * 4 + op) * size + delta % size

    def step(request, mode, ticket, reset=False):
        # The ticket is a return sideband; only the decision consumes an entry.
        def pins():
            item = pending[0] if pending else None
            space = not pending or mode in (1, 2)
            return dict(src_status=4 * space + ticket, dst_data=word(item),
                        dst_valid=int(bool(pending)),
                        send_now=int(bool(item) and item[1] == 2 and mode == 1),
                        negative=int(bool(item) and item[2] < 0))

        row = dict(inputs=dict(rst=int(reset), src_data=word(request),
                               src_valid=int(request is not None), dst_status=4 * mode + ticket))
        if rows:
            row["before"] = pins()
        if reset:
            traffic["reset_cancelled"] += len(pending)
            pending.clear()
            request = None
        else:
            removed = False
            if pending:
                encodings.add((pending[0][1], mode, ticket))
                if mode in (1, 2):
                    old = pending.pop()
                    traffic["delivered" if mode == 1 else "dropped"] += 1
                    traffic["sent"] += mode == 1 and old[1] == 2
                    removed = True
                else:
                    traffic["stalled"] += 1
            if request is not None and not pending:
                pending.append(request)
                traffic["accepted"] += 1
                traffic["replaced"] += removed
                request = None
        row["expect"] = pins()
        rows.append(row)
        return request

    first = (5, 2, -size // 2)
    second = (1, 1, size // 2 - 1)
    step(first, 1, 0, reset=True)
    step(first, 0, 1)
    step(second, 0, 2)
    step(second, 3, 3)
    step(second, 1, 1)
    step((7, 3, -1), 2, 2)
    step(None, 0, 3)
    step(first, 1, 0, reset=True)
    step((0, 0, 0), 0, 1)
    step(None, 1, 3)
    step((2, 2, -1), 0, 1)
    step(None, 2, 1)

    # Preload each operation, test each possible feedback word, drain the slot.
    for op in range(4):
        for receipt in range(16):
            step((op, op, -1), 0, 0)
            step(None, *divmod(receipt, 4))
            step(None, 1, 0)
    rng = Random(125)
    request = None
    for i in range(306):
        if request is None and rng.randrange(5):
            request = (rng.randrange(8), rng.randrange(4), rng.randrange(-size // 2, size // 2))
        request = step(request, rng.randrange(4), rng.randrange(4), reset=i in (54, 117, 289))
    step(request, 1, 0)
    step(None, 1, 0)
    if (pending or len(encodings) != 64 or traffic["accepted"] !=
            traffic["delivered"] + traffic["dropped"] + traffic["reset_cancelled"]):
        raise ValueError(traffic)
    return inputs, outputs, rows, dict(traffic)
