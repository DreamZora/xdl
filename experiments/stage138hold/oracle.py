"""Byte-indexed color table and transaction ledger, independent of memory banks."""
from collections import Counter

OUTPUTS = dict(grant=2, collision=1, q=16)


def ports(depth):
    return dict(rst=1, re=2, we=2, ra=2*(2*depth-1).bit_length(),
                wa=2*(depth-1).bit_length(), data=32, mask=4)


def palette(depth, parallel):
    widths = ports(depth)
    colors = [None] * (2*depth)
    pixels = [0, 0]
    order = [0, 1]
    cycles = []
    writes = []
    stats = Counter()

    def step(patches=(None, None), reads=(None, None), reset=False):
        inputs = dict.fromkeys(widths, 0)
        inputs["rst"] = int(reset)
        enables = [set(), set()]
        for i, patch in enumerate(patches):
            if patch is not None:
                addr, color, mask = patch
                inputs["we"] |= 1 << i
                inputs["wa"] |= addr << (i*widths["wa"]//2)
                inputs["data"] |= color << (i*16)
                inputs["mask"] |= mask << (i*2)
                if not reset and addr < depth:
                    enables[i] = {2*addr+j for j in range(2) if mask & (1 << j)}
                if not reset and not enables[i]:
                    stats["ignored"] += 1
        for i, cursor in enumerate(reads):
            if cursor is not None:
                inputs["re"] |= 1 << i
                inputs["ra"] |= cursor << (i*widths["ra"]//2)
        conflict = bool(enables[0] & enables[1])

        def grants():
            active = [i for i in order if enables[i]]
            if parallel:
                return [] if conflict else active
            return active[:1]

        def sample():
            return dict(grant=dict(value=sum(1 << i for i in grants()), known=3),
                        collision=dict(value=int(conflict), known=1),
                        q=dict(value=sum((v or 0) << (i*8) for i, v in enumerate(pixels)),
                               known=sum(255 << (i*8) for i, v in enumerate(pixels)
                                         if v is not None)))

        before = sample() if cycles else None
        accepted = grants()
        if reset:
            order[:] = [0, 1]
            pixels[:] = [0, 0]
        else:
            stats["collisions"] += conflict
            stats["two"] += len(accepted) == 2
            stats["shared_row"] += len(accepted) == 2 and patches[0][0] == patches[1][0]
            for i, cursor in enumerate(reads):
                if cursor is None:
                    stats[f"hold_{i}"] += 1
                else:
                    pixels[i] = colors[cursor] if cursor < len(colors) else 0
                    stats["reads"] += 1
                    stats["read_old"] += any(cursor in enables[w] for w in accepted)
                    stats["read_zero"] += cursor >= len(colors)
                    stats["unknown"] += pixels[i] is None
            for writer in accepted:
                for byte in enables[writer]:
                    colors[byte] = patches[writer][1] >> (8 * (byte % 2)) & 255
                stats["bytes"] += len(enables[writer])
                stats[f"accepted_{writer}"] += 1
                if not parallel:
                    order[:] = [1-writer, writer]
        cycles.append(dict(inputs=inputs, before=before, after=sample()))
        writes.append([(i, *patches[i]) for i in accepted])
        return [i for i in order if enables[i] and i not in accepted]

    def issue(a, b, cursors=(None, None)):
        pair = (a, b)
        for i in step(pair, cursors):
            retry = [None, None]
            retry[i] = pair[i]
            if step(retry):
                raise ValueError("single retry was not accepted")
            stats["retries"] += 1

    step(((0, 0xffff, 3), (0, 0, 3)), reset=True)
    if depth == 5:
        issue((0, 0x421b, 1), None)
        step(reads=(0, 1))
        issue((7, 0xee22, 3), (5, 0x44cc, 2), (10, 15))
    for a in range(0, depth, 2):
        issue((a, (a*691+73) % 65536, 3),
              (a+1, (a*411+0x92aa) % 65536, 3) if a+1 < depth else None)
    step(reset=True)
    issue((2, 0xcc15, 1), (2, 0x2766, 2), (4, 5))
    issue((2, 0xf016, 3), (2, 0x2832, 2), (5, 4))
    issue((4, 0xab12, 2), (0, 0x1234, 3), (9, None))
    step(reads=(5, 1))
    for k in range(16 if depth == 5 else depth):
        addr = k % depth
        for m in range(16 if depth == 5 else 2):
            mask = (m + k) & 15
            other = addr if m % 2 == 0 else (addr+3) % depth
            issue((addr, 0x31de ^ (k*257) ^ m, mask & 3),
                  (other, 0xd4a1 ^ (k*13) ^ m, mask >> 2),
                  (None if k % 3 == 0 else 2*addr+(m & 1),
                   2*other+((k+1) & 1) if k % 5 else None))
    issue((0, 0xdead, 3), (depth-1, 0xcafe, 3))
    step(((0, 0xc1e0, 3), (1, 0xbad, 3)), reset=True)
    for i in range(depth):
        step(reads=(2*i+1, 2*(depth-1-i)))
    return cycles, writes, dict(stats, cycles=len(cycles))
