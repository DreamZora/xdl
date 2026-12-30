"""Frozen independent references: sums over each clock history and per-bit cells."""
from collections import Counter
from random import Random


def meters(inverted=False):
    counts = Counter()
    contributions = [None, None]
    past = [None, None]
    phase = [0, 0]
    rows = []
    rng = Random(40957)
    for i in range(1537):
        # Counters run on different calendars. Hold each clock high during
        # an asserted reset to detect a mistaken asynchronous clear.
        now = [int(i % 4 in (1, 2)), int(i % 6 in (1, 2, 3))]
        if 97 <= i < 149:
            now[0] = 1
        if 501 <= i < 550:
            now[1] = 1
        reset = [i < 2 or 111 <= i <= 123 or i in (229, 613, 997),
                 i < 2 or 511 <= i <= 530 or i in (301, 613, 1021)]
        run = [rng.randrange(4) != 0, rng.randrange(5) != 0]
        weight = [rng.randrange(32), rng.randrange(512)]
        active = [not phase[k] and now[k] == 1 for k in range(2)]
        x = dict(ca=now[0], cb=now[1] ^ int(inverted),
                 clear_a=int(reset[0]), clear_b=int(reset[1]) ^ int(inverted),
                 run_a=int(run[0]), run_b=int(run[1]),
                 delta_a=weight[0], delta_b=weight[1])
        y = {}
        counts["both" if all(active) else "one" if any(active) else "none"] += 1
        for k, key in enumerate("ab"):
            width = (5, 9)[k]
            if active[k]:
                if reset[k]:
                    contributions[k] = []
                    past[k] = 0
                    counts[key + "_reset"] += 1
                else:
                    past[k] = sum(contributions[k]) % (1 << width)
                    if run[k]:
                        contributions[k].append(weight[k])
                        counts[key + "_updates"] += 1
                    else:
                        counts[key + "_hold"] += 1
            elif reset[k] and i > 1:
                counts[key + "_reset_without_edge"] += 1
            y[key] = None if contributions[k] is None else sum(contributions[k]) % (1 << width)
            y["old_" + key] = past[k]
        rows.append(dict(inputs=x, expect=y))
        phase = now
    return rows, counts


def pages(forward=True):
    cells = [list(f"{word:013b}"[::-1]) for word in (0x1023, 0xABC, 0x1FFE, 1, 0x1952)]
    counts = Counter()
    rows = []
    output = None
    rng = Random(37031)
    for i in range(1553):
        if i < 10:
            src, dst = 4, 4
            fetch, replace = 1, int(i in (0, 2, 5, 6, 8))
            value, marks = 0x0ABC, 0x1555
            if i == 5:
                marks = 0
            if i == 6:
                fetch, value, marks = 0, 11, 31
        elif i >= 1548:
            src, dst = i - 1548, 7
            fetch, replace, value, marks = 1, 0, 0, 0
        else:
            src, dst = rng.randrange(8), rng.randrange(8)
            if i % 5 == 0:
                src = dst
            fetch, replace = rng.randrange(3) != 0, rng.randrange(4) != 0
            value = rng.randrange(8192)
            marks = rng.choice((0, 8191, 1, 4096, rng.randrange(8192)))
        x = dict(rst=int(i in (0, 8, 739)), replace=int(replace), fetch=int(fetch),
                 src=src, dst=dst, value=value, marks=marks)
        row = dict(inputs=x)
        if i:
            row["before"] = output
        if x["rst"]:
            output = dict(item=0, previous=0, writes=0)
            counts["reset"] += 1
        else:
            def lookup():
                return int("".join(reversed(cells[src])), 2) if src < len(cells) else 0
            old = lookup()
            write = bool(replace and dst < len(cells) and marks)
            if write:
                counts["writes"] += 1
                counts["partial"] += marks != 8191
                for bit in range(13):
                    if marks & (1 << bit):
                        cells[dst][bit] = str((value >> bit) % 2)
                        counts["bits"] += 1
            counts["collisions"] += bool(fetch and write and src == dst)
            counts["read_oob"] += bool(fetch and src >= len(cells))
            counts["write_oob"] += bool(replace and dst >= len(cells))
            counts["zero_mask"] += bool(replace and not marks and dst < len(cells))
            counts["write_during_hold"] += write and not fetch
            item = (lookup() if forward else old) if fetch else output["item"]
            output = dict(item=item, previous=output["item"],
                          writes=(output["writes"] + int(write)) % 128)
        row["expect"] = output
        rows.append(row)
    return rows, counts
