"""Use a connector pin schedule, not Xumi's table expressions, as the oracle."""
from random import Random


def loom(w):
    # Physical wiring: channel, source offset, output offset, width
    step = w + 3
    wires = [(4, 4*step, 0, w+3), (5, 5*step, w+3, w+1),
             (0, 0, 2*w+4, w), (2, 2*step, 3*w+4, w+2)]
    inputs = dict(clk=1, rst=1, load=6, raw=6*step)
    outputs = dict(frame=4*w+6)
    patterns = [(1, 63, 1), (0, 63, 1 << (4*step)), (0, 0, 0)]
    for bit in range(6*step):
        patterns.extend([(0, 63, 1 << bit), (0, 1 << (bit//step), 0)])
    rng = Random(13903)
    patterns.extend((int(i in (37, 178)), rng.randrange(64), rng.getrandbits(6*step))
                    for i in range(256))
    frame = 0
    rows = []
    for reset, load, raw in patterns:
        row = dict(inputs=dict(rst=reset, load=load, raw=raw))
        if rows:
            row["before"] = dict(frame=frame)
        for channel, start, out, count in wires:
            if load & (1 << channel):
                for j in range(count):
                    frame &= ~(1 << (out+j))
                    frame |= ((raw >> (start+j)) & 1) << (out+j)
        if reset:
            frame = 0
        row["expect"] = dict(frame=frame)
        rows.append(row)
    return inputs, outputs, rows


def display(mode):
    # Two independent panels use the same raw connector. First expected outputs
    # consume every possible 12-bit input, not a derived Xumi layout.
    low_to_high = {
        "start": (1, 2, 4, 7, 9, 11),
        "answer": (8, 10, 11, 2, 3, 6),
        "moved": (7, 9, 10, 1, 2, 5),
        "mask": (9, 10, 11, 3, 4, 6),
    }[mode]
    return (dict(ribbon=12), dict(lamps=6),
            [dict(inputs=dict(ribbon=x),
                  expect=dict(lamps=sum(((x >> p) & 1) << i for i, p in enumerate(low_to_high))))
             for x in range(4096)])
