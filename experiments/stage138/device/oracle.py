"""Two masked writers, two independent byte addresses, one flat byte array."""
from collections import Counter

INPUTS = dict(rst=1, re=2, we=2, ra=18, wa=16, data=32, mask=4)
OUTPUTS = dict(grant=2, collision=1, q=16)


def requests():
    """Same batches for both policies, before retry cycles are inserted."""
    yield dict(rst=1, we=3)
    for i in range(128):
        yield dict(wa=(i, 255-i), data=(0x8100+i, 0x40ff-i), re=0, we=3)
    yield dict(rst=1, we=3)
    for i in range(256):
        # Both readers see old data even when the two halves are updated.
        yield dict(wa=(i, i), data=(i * 199, 0xffff - i * 229), we=3,
                   ra=(2*i + i % 2, 2*i + 1 - i % 2), mask=6 if i % 2 else 9)
    for i in range(256):
        # All mask pairs, including empty requests, collisions and stalled readers.
        yield dict(wa=(i, i if i < 128 else i ^ 63), data=(i * 179, 0xfffe - i * 239),
                   ra=(511-i, i * 19 % 512), re=i // 16 % 4, we=3, mask=i % 16)
    yield dict(wa=(0, 255), data=(0xabcd, 0x3377), we=3, ra=(1, 510))
    yield dict(rst=1, we=3)
    for i in range(512):
        yield dict(ra=(i, 511-i))


def samples(parallel):
    table = [None] * 512
    q = [0, 0]
    prefer = 0
    rows = []
    counts = Counter()

    def edge(*, wa=(0, 0), data=(0, 0), mask=15, ra=(0, 0), re=3, we=0, rst=0):
        nonlocal prefer
        pins = dict(rst=rst, re=re, we=we, wa=wa[0] | wa[1] << 8, data=data[0] | data[1] << 16,
                    mask=mask, ra=ra[0] | ra[1] << 9)
        updates = [{2*wa[i] + j: data[i] >> (8*j) & 255 for j in range(2)
                    if not rst and we >> i & 1 and mask >> (2*i+j) & 1} for i in range(2)]
        collide = not updates[0].keys().isdisjoint(updates[1])
        pending = [i for i in (0, 1) if updates[i]]

        def winners():
            if parallel:
                return [] if collide else pending
            return [prefer] if len(pending) == 2 else pending

        def capture():
            return dict(grant=sum(1 << i for i in winners()),
                        collision=int(collide), q=q[0] | q[1] << 8)

        before = capture() if rows else None
        granted = winners()
        if rst:
            prefer = 0
            q[:] = [0, 0]
        else:
            for i in (0, 1):
                if (re >> i) & 1:
                    q[i] = table[ra[i]]
                    counts["reads"] += 1
                    counts["read_old"] += any(ra[i] in updates[w] for w in granted)
                else:
                    counts[f"hold_{i}"] += 1
            for i in granted:
                prefer = 1 - i
                for address, byte in updates[i].items():
                    table[address] = byte
                    counts["bytes"] += 1
                counts[f"writes_{i}"] += 1
            counts["collision"] += collide
            counts["two_writes"] += len(granted) == 2
            counts["split_word"] += len(granted) == 2 and wa[0] == wa[1]
            counts["empty_mask"] += we.bit_count() - len(pending)
        rows.append(dict(inputs=pins, before=before, after=capture()))
        return [i for i in pending if i not in granted]

    for batch in requests():
        counts["batches"] += 1
        for i in edge(**batch):
            # Keep each rejected write unchanged, turn off reads and retry it alone.
            blocked = edge(**dict(batch, we=1 << i, re=0))
            if blocked:
                raise ValueError(("retry failed", len(rows), batch))
            counts["retries"] += 1
    return rows, dict(counts, cycles=len(rows))
