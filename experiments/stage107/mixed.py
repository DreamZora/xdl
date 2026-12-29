"""Three equally wide payload types in one module. Treat a whole row as a single queue item."""
from itertools import product

INPUTS = dict(clk=1, rst=1, valid=1, ready=1, flip=1, tag_a=2, tag_b=2, op_a=2, op_b=2, num_a=2, num_b=2)
OUTPUTS = dict(available=1, pending=1, count=2, tag=2, op=2, num=2)


def vectors():
    q = []

    def expected():
        tag, op, num = q[0] if q else (0, 0, 0)
        return dict(available=int(len(q) < 2 or ready), pending=int(bool(q)),
                    count=len(q), tag=tag, op=op, num=num)

    for i, (t, c, n) in enumerate(product(range(4), repeat=3)):
        for j in range(9):
            rst, valid, ready, flip = int(j == 0), int(1 <= j <= 6), int(j >= 4), int(j in (1, 3, 4, 6))
            a = t, c, n
            b = 3-t, 3-c, 3-n
            row = dict(inputs=dict(rst=rst, valid=valid, ready=ready, flip=flip,
                                   tag_a=t, tag_b=b[0], op_a=c, op_b=b[1], num_a=n, num_b=b[2]))
            if i or j:
                row["before"] = expected()
            if rst:
                q.clear()
            else:
                if q and ready:
                    q.pop(0)
                if valid and len(q) < 2:
                    q.append(b if flip else a)
            yield dict(row, expect=expected())
