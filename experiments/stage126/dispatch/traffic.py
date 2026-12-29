"""Independent per-destination order, capacity and cancellation model."""
from collections import Counter, deque
from random import Random

from experiments.stage78lang.replay import require


def workload(width, depth, stages):
    inputs = dict(clk=1, rst=1, stop=stages, service_data=width, service_valid=1,
                  maintenance_data=width, maintenance_valid=1, apply_ready=1, audit_ready=1)
    outputs = dict(service_ready=1, maintenance_ready=1, apply_data=width, apply_valid=1,
                   audit_data=width, audit_valid=1, from_maintenance=1, used=depth.bit_length())
    limits = [1, depth] + [1] * stages
    storage = [deque() for _ in limits]
    counts, rows = Counter(), []
    # Tokens carry an extra serial number to distinguish equal payloads in the ledger.
    pending = [None, None]
    expected = [deque(), deque()]
    offered = [None, None]
    turn, locked = 0, None
    rng = Random(126)

    def step(a=None, b=None, *, sinks=3, stop=0, reset=False):
        nonlocal turn, locked
        for i, new in enumerate((a, b)):
            if new is not None:
                require(offered[i] is None, (i, offered, new))
                offered[i] = new
        sample = offered.copy()
        take = [bool(sinks & 1), bool(sinks & 2)]
        admit = [True, True] + [not (stop >> i & 1) for i in range(stages)]

        def pins():
            room = all(item is None or ready for item, ready in zip(pending, take))
            for box, capacity, open_gate in reversed(list(zip(storage, limits, admit))):
                room = open_gate and (len(box) < capacity or room)
            order = (turn, 1 - turn) if locked is None else (locked,)
            chosen = next((i for i in order if sample[i] is not None), None)
            return dict(service_ready=int(room and chosen != 1),
                        maintenance_ready=int(room and chosen != 0),
                        apply_data=pending[0][1] if pending[0] else 0,
                        apply_valid=int(pending[0] is not None),
                        audit_data=pending[1][1] if pending[1] else 0,
                        audit_valid=int(pending[1] is not None),
                        from_maintenance=int(chosen == 1), used=len(storage[1]))

        row = dict(inputs=dict(rst=int(reset), stop=stop,
                               service_data=offered[0] or 0, service_valid=int(offered[0] is not None),
                               maintenance_data=offered[1] or 0, maintenance_valid=int(offered[1] is not None),
                               apply_ready=int(take[0]), audit_ready=int(take[1])))
        if rows:
            row["before"] = pins()
        if reset:
            for i in (0, 1):
                counts[f"cancelled_{i}"] += len(expected[i])
                expected[i].clear()
                offered[i] = pending[i] = None
            for box in storage:
                box.clear()
            turn, locked = 0, None
        else:
            for i in (0, 1):
                if pending[i] and take[i]:
                    require(expected[i].popleft() == pending[i], (len(rows), i, pending[i]))
                    counts[f"delivered_{i}"] += 1
                    pending[i] = None
            counts["split"] += pending.count(None) == 1
            if pending == [None, None] and storage[-1]:
                pending[:] = [storage[-1].popleft()] * 2
            had_buffer = bool(storage[0])
            # Walk backwards, moving each accepted token at most one boundary.
            for j in range(len(storage) - 1, 0, -1):
                if admit[j] and len(storage[j]) < limits[j] and storage[j - 1]:
                    storage[j].append(storage[j - 1].popleft())
            counts["full_replace"] += (had_buffer and not storage[0]
                                       and row["before"]["used"] == depth)
            if offered != [None, None]:
                owner = row["before"]["from_maintenance"]
                if not storage[0]:
                    counts["accepted"] += 1
                    item = (counts["accepted"], offered[owner])
                    storage[0].append(item)
                    for queue in expected:
                        queue.append(item)
                    offered[owner] = None
                    turn, locked = 1 - owner, None
                else:
                    counts["locked"] += 1
                    locked = owner
        row["expect"] = pins()
        rows.append(row)

    # Match the public example, then fill all storage and replace at full capacity.
    step(reset=True)
    step(13, 5)
    for _ in range(stages + 2):
        step()
    step(sinks=1)
    step()
    step()
    for i in range(500):
        new = [rng.getrandbits(width) if x is None and (i < 32 or rng.randrange(5)) else None
               for x in offered]
        if i < 32:
            step(*new, sinks=0 if i < 16 else 3)
        else:
            step(*new, sinks=rng.randrange(4), stop=rng.randrange(1 << stages) if i % 3 else 0,
                 reset=i in (56, 160, 281, 432))
    for _ in range(sum(limits) + 4):
        step()
    for i in (0, 1):
        require(not expected[i] and counts["accepted"] == (
            counts[f"delivered_{i}"] + counts[f"cancelled_{i}"]), counts)
    require(all(counts[k] for k in ("full_replace", "split", "locked", "cancelled_0", "cancelled_1")),
            counts)
    return inputs, outputs, rows, dict(counts)
