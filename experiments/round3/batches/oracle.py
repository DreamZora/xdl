"""Reference bytes and transaction prefix, independent of the Xumi state equations."""
from collections import Counter, deque
from random import Random

INPUTS = dict(rst=1, valid_in=1, word_in=21, permit=1, ready_out=1)
OUTPUTS = dict(ready_in=1, part_valid=1, part_ready=1, part_byte=8, part_tag=3,
               part_last=1, half=1, partial=8, valid_out=1, word_out=21, done=1)
SOURCES = ("experiments/round3/batches/Batch.xum",)
GRAPH = {"Batch": {}}


def word(tag, end, short, data):
    return tag << 18 | end << 17 | short << 16 | data


def length(value):
    return 1 if value & (1 << 16) else 2


def frames():
    """Split before scheduling, concatenate only released bytes, then enqueue."""
    fragments, completed = deque(), deque()
    prefix = bytearray()
    done = 0
    cycle = 0

    def sample(permit, ready):
        tag, value, last, _ = fragments[0] if fragments else (0, 0, 0, 0)
        can_release = bool(permit and (not last or not completed or ready))
        return dict(ready_in=int(not fragments or (last and can_release)),
                    part_valid=int(bool(fragments)), part_ready=int(can_release),
                    part_byte=value, part_tag=tag, part_last=last,
                    half=int(bool(prefix)), partial=prefix[0] if prefix else 0,
                    valid_out=int(bool(completed)), word_out=completed[0] if completed else 0,
                    done=done)

    def tick(item=None, permit=1, ready=1, reset=0):
        nonlocal done, cycle
        cycle += 1
        pins = dict(rst=reset, valid_in=int(item is not None), word_in=item or 0,
                    permit=permit, ready_out=ready)
        before = sample(permit, ready)
        done = 0
        if reset:
            fragments.clear()
            completed.clear()
            prefix.clear()
        else:
            if completed and ready:
                done = (completed.popleft() >> 17) & 1
            if fragments and before["part_ready"]:
                _, value, last, header = fragments.popleft()
                prefix.append(value)
                if last:
                    completed.append(header | int.from_bytes(prefix, "little"))
                    prefix.clear()
            if item is not None and before["ready_in"]:
                data = (item & 65535).to_bytes(2, "little")[:length(item)]
                fragments.extend((item >> 18, byte, int(i == len(data)), item & ~65535)
                                 for i, byte in enumerate(data, 1))
        return pins, sample(permit, ready), before if cycle > 1 else dict.fromkeys(OUTPUTS, 0)

    a = word(5, 0, 0, 0xa35c)
    b = word(5, 1, 1, 0xff5c)
    c = word(2, 1, 1, 0xff5c)
    yield tick(reset=1)
    yield tick(a, permit=0)
    yield tick(b, permit=0)
    yield tick(b, ready=0)
    yield tick(b, ready=0)
    yield tick(c, ready=0)
    yield tick(c)
    yield tick(permit=0)
    for _ in range(4):
        yield tick()
    d, e = word(3, 1, 0, 0x8820), word(4, 1, 0, 0x7f42)
    yield tick(d, ready=0)
    yield tick(e, ready=0)
    yield tick(e, ready=0)
    yield tick(ready=0)
    yield tick(a, reset=1)
    # Identical adjacent tails remain two independent batches.
    for _ in range(3):
        yield tick(c)
    for _ in range(4):
        yield tick()

    rng = Random(0x3b7)
    queue = deque()
    for n in range(96):
        count = n % 5 + 1
        for i in range(count):
            queue.append(word((n * 3) % 8, int(i == count - 1), rng.randrange(2),
                              rng.randrange(65536)))
    while queue:
        row = tick(queue[0], int(rng.randrange(4) != 0), int(rng.randrange(3) != 0))
        yield row
        if row[2]["ready_in"]:
            queue.popleft()
        if cycle > 4000:
            raise TimeoutError("reference did not accept the input prefix")
    for _ in range(6):
        yield tick()


def audit(rows):
    """Check each accepted prefix in words and bytes without predicting ready."""
    pending, expected = deque(), deque()
    totals = Counter()
    for n, (pins, after, before) in enumerate(rows, 1):
        if pins["rst"]:
            totals["cancelled_words"] += len(pending)
            totals["unreleased_cancelled_bytes"] += len(expected)
            if n > 1:  # No defined observation precedes the first reset.
                totals["discarded_half"] += before["half"]
            pending.clear()
            expected.clear()
            if after["done"] or after["valid_out"] or after["half"] or after["part_valid"]:
                raise ValueError(f"reset {n}")
            continue
        release = before["part_valid"] and before["part_ready"]
        consume = before["valid_out"] and pins["ready_out"]
        accept = pins["valid_in"] and before["ready_in"]
        if accept and consume and release:
            totals["triple"] += 1
        if consume:
            if not pending or pending.popleft() != before["word_out"]:
                raise ValueError(f"output word {n}")
            totals["delivered_words"] += 1
        if after["done"] != (consume and (before["word_out"] >> 17) & 1):
            raise ValueError(f"completion {n}")
        totals["batches"] += after["done"]
        if release:
            fragment = before["part_tag"], before["part_byte"], before["part_last"]
            if not pins["permit"] or not expected or expected.popleft() != fragment:
                raise ValueError(f"fragment {n}")
            totals["released_bytes"] += 1
        if accept:
            raw = pins["word_in"]
            count = length(raw)
            pending.append(raw if count == 2 else raw & ~0xff00)
            expected.extend((raw >> 18, (raw >> (8*i)) & 255, int(i + 1 == count))
                            for i in range(count))
            totals["accepted_words"] += 1
            totals["accepted_bytes"] += count
        totals["peak_words"] = max(totals["peak_words"], len(pending))
        if len(pending) > 2:
            raise ValueError(f"overflow {n}")
    if pending or expected or totals["peak_words"] != 2:
        raise ValueError("not full and drained")
    return dict(totals)


# Each edit is applied to a fresh copy. The top-level faults affect all versions.
FAULTS = {
    "permit": ("permit & (!final_byte | room)", "(!final_byte | room)", (2, "part_ready", 0, 1)),
    "tag": ("slice(slot, 20, 18) : 0", "(slice(slot, 20, 18) ^ 1) : 0", (2, "part_tag", 5, 4)),
    "capture": ("transfer & !final_byte", "transfer & final_byte", (4, "partial", 92, 0)),
    "leak": ("holding ? saved : 0", "saved", (5, "partial", 0, 92)),
    "withdraw": ("drive valid_out = full", "drive valid_out = full & ready_out",
                 (5, "valid_out", 1, 0)),
    "padding": ("single ? 0 : octet", "single ? slice(slot, 15, 8) : octet",
                (7, "word_out", word(5, 1, 1, 0x5c), word(5, 1, 1, 0xff5c))),
    "early": ("last_batch & ready_out", "last_batch", (16, "done", 0, 1)),
    "ghost": ("reg retired: bit = 0", "reg retired: bit = 1", (1, "done", 0, 1)),
}

# Freeze the corrected phase from the independent baseline review. The
# permission input is combinational even before the first accepted word.
FAULTS = {name: ("Batch.xum", old, new, (n, "before" if name == "permit" else "after",
                                         pin, expected, actual))
          for name, (old, new, (n, pin, expected, actual)) in FAULTS.items()}
