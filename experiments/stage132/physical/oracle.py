"""One logical byte table. No physical RAMs, tags or pipeline state in this model."""
from collections import Counter
from itertools import product

OUTPUTS = dict(grant=2, collision=1, q=32)


def inputs(depth):
    return dict(rst=1, re=2, we=2, addr=2 * max(1, (depth - 1).bit_length()), data=32, mask=4)


def samples(dual, depth):
    width = inputs(depth)["addr"] // 2
    words = [[None, None] for _ in range(depth)]
    result = [0] * 4
    last = 1
    rows = []
    counts = Counter()

    def edge(a=0, b=0, da=0, db=0, *, mask=15, re=3, we=0, rst=0):
        nonlocal last
        addr = (a, b)
        data = (da, db)
        pins = dict(rst=rst, re=re, we=we, addr=a | b << width, data=da | db << 16, mask=mask)
        targets = [{(addr[i], j) for j in range(2) if not rst and we >> i & 1
                    and mask >> (2*i+j) & 1 and addr[i] < depth} for i in range(2)]
        overlap = bool(targets[0] & targets[1])
        pending = [i for i in range(2) if targets[i]]

        def winners():
            if dual:
                return [] if overlap else pending
            return ([i for i in pending if i != last] or pending)[:1]

        def capture():
            return dict(grant=dict(known=3, value=sum(1 << i for i in winners())),
                        collision=dict(known=1, value=int(overlap)),
                        q=dict(known=sum(255 << (8*k) for k, v in enumerate(result) if v is not None),
                               value=sum(v << (8*k) for k, v in enumerate(result) if v)))

        before = capture() if rows else None
        accepted = winners()
        if rst:
            result[:] = [0] * 4
            last = 1
        else:
            for i, address in enumerate(addr):
                if re >> i & 1:
                    result[2*i:2*i+2] = words[address] if address < depth else [0, 0]
                    counts["reads"] += 1
                else:
                    counts[f"hold_{i}"] += 1
            for i in accepted:
                for address, j in targets[i]:
                    words[address][j] = data[i] >> (8*j) & 255
                    counts["bytes"] += 1
                last = i
                counts[f"writes_{i}"] += 1
            counts["overlap"] += overlap
            counts["two_writes"] += len(accepted) == 2
            counts["split_word"] += len(accepted) == 2 and a == b
            counts["empty_mask"] += sum(bool(we >> i & 1) and not (mask >> (2*i) & 3)
                                        for i in range(2))
            counts["partial_unknown"] += any(v is None for v in result) and any(v is not None for v in result)
        rows.append(dict(inputs=pins, before=before, after=capture()))
        return [i for i in pending if i not in accepted]

    def pair(a, b, da, db, mask=15, re=3):
        # Only replay blocked writes. Overlap rejects both ports in the dual
        # design: resubmit those writes individually, in source order.
        for i in edge(a, b, da, db, mask=mask, re=re, we=3):
            edge(a, b, da, db, mask=mask, re=0, we=1 << i)
            counts["retries"] += 1

    edge(rst=1, we=3)
    if depth == 3:
        # The as-yet unwritten byte must remain X even after a partial write.
        edge(0, 0, 0x19f2, 0xa711, we=1, mask=1)
        edge(0, 0)
        edge(1, 0, re=2)
        for i in range(depth):
            edge(i, 0, i * 347, 0, we=1)
        for a, b, mask, re in product(range(4), range(4), range(16), range(4)):
            pair(a, b, 0xf0b1 ^ (mask << 8) ^ a, 0xea54 ^ (mask << 5) ^ b, mask, re)
    else:
        # Two DMA clients fill the halves of a line buffer, then patch
        # independent byte planes and read the previously visible words.
        for i in range(128):
            pair(i, 255-i, 0x8100+i, 0x40ff-i, re=0)
        edge(0, 255, rst=1, we=3)
        for i in range(256):
            pair(i, i, i * 313 % 65536, i * 409 % 65536, 6 if i % 2 else 9, i % 4)
        for i in range(256):
            pair(i, i if i < 128 else i ^ 63, i * 179, 0xfffe - i * 239, i % 16)
    pair(0, depth-1, 0xabcd, 0x3377)
    edge(0, depth-1, 0xffff, 0xffff, rst=1, we=3)
    for i in range(depth):
        edge(i, depth-1-i)
    return rows, dict(counts, cycles=len(rows))
