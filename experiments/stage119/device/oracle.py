"""A single 256-word logical table; physical replication is not part of the oracle."""
from collections import Counter


def stimulus(readers):
    active = (1 << readers) - 1

    def pins(a=0, b=0, *, enable=active, addr=0, data=0, mask=0xffff, write=0, rst=0):
        return dict(rst=rst, re=enable & active, raddr=a | (b << 8 if readers == 2 else 0),
                    we=write, waddr=addr, wdata=data, mask=mask)

    # No image contract. Do not observe a word until software has initialized it.
    yield pins(write=1, rst=1)
    for i in range(256):
        yield pins(enable=0, write=1, addr=i, data=(i*257 + 0x9163) & 0xffff)
    yield pins(255, 255, rst=1, write=1, addr=255)
    for i in range(256):
        yield pins(i, i ^ 0xff)

    # Exercise both the current conflict and a write still pending on the hard RAM pins.
    for i in range(16):
        word = (1 << i) ^ 0x9163
        yield pins(0, 0, write=1, addr=0, data=word, mask=1 << i)
        yield pins(0, 0, write=1, addr=0, data=0x9163, mask=0, enable=i % 4)
        yield pins(0, 0, write=1, addr=0, data=0x9163, mask=1 << i, enable=3 - i % 4)
    for i in range(256):
        j = (17*i + 3) % 256
        yield pins(i, j, enable=i % 4, addr=j if i % 2 else i, write=1,
                   data=(0x1357*i) & 0xffff, mask=0xf0f0 if i < 128 else 0x0f0f)

    yield pins(253, 17, write=1, addr=17, data=0xbeef, mask=0xaaaa)
    yield pins(73, 73, rst=1, write=1, addr=17, data=0xdead)
    for i in range(256):
        yield pins(i, (i+137) % 256)


def reference(readers, policy):
    words = {}
    outputs = [0] * readers
    counts = Counter()
    rows = []

    def packed():
        return dict(q=sum(word << (16 * i) for i, word in enumerate(outputs)))

    for pins in stimulus(readers):
        row = {"inputs": pins}
        if rows:
            row["before"] = packed()
        if pins["rst"]:
            counts["resets"] += 1
            outputs = [0] * readers
        else:
            dest, mask = pins["waddr"], pins["mask"]
            written = pins["we"] and mask
            if written:
                counts["writes"] += 1
                if mask != 0xffff:
                    counts["partial"] += 1
                merged = pins["wdata"] if mask == 0xffff else (
                    (pins["wdata"] & mask) | (words[dest] & ~mask))
            for i in range(readers):
                if not (pins["re"] >> i) & 1:
                    counts[f"hold_{i}"] += 1
                    continue
                address = (pins["raddr"] >> (i * 8)) & 255
                value = words[address]
                if written and dest == address:
                    counts[f"collision_{i}"] += 1
                    if policy == 2:
                        value = merged
                outputs[i] = value
            if written:
                words[dest] = merged
        row["expect"] = packed()
        rows.append(row)
    return rows, dict(counts, cycles=len(rows), observations=len(rows)*2 - 1)
