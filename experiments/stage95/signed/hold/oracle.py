"""The origin and two signed integer vectors determine an oriented triangle."""

from itertools import product


def vectors():
    wide = range(-4, 4)
    narrow = range(-2, 2)
    for ax, ay, bx, by in product(wide, wide, narrow, narrow):
        # Twice the signed area by expansion around A, independent of the HDL's order key.
        area2 = (bx - ax) * (-ay) - (by - ay) * (-ax)
        yield {
            "inputs": dict(ax=ax % 8, ay=ay % 8, bx=bx % 4, by=by % 4),
            "expect": dict(xy=(ax * by) % 32, yx=(ay * bx) % 32,
                           ccw=int(area2 > 0), cw=int(area2 < 0)),
        }


# Single edits in the explicit project. The typed form repeats their intents.
FAULTS = {
    "unsigned": ("smul(ax, by)", "umul(ax, by)"),
    "wrong_axis": ("smul(ay, bx)", "smul(ax, bx)"),
    "tie": ("p_order > q_order", "p_order >= q_order"),
}


def faulty(rows, fault):
    for row in rows:
        pins, out = row["inputs"], row["expect"]
        if fault == "tie":
            yield row | dict(expect=out | dict(ccw=1 - out["cw"]))
            continue
        # Even a corrupted product is still ordered as a five-bit signed value.
        p, q = out["xy"], out["yx"]
        if fault == "unsigned":
            p = pins["ax"] * pins["by"]
        elif fault == "wrong_axis":
            ax = pins["ax"] - (8 if pins["ax"] >= 4 else 0)
            bx = pins["bx"] - (4 if pins["bx"] >= 2 else 0)
            q = (ax * bx) % 32
        else:
            raise ValueError(fault)
        signed_p, signed_q = p - 32 * (p >= 16), q - 32 * (q >= 16)
        yield row | dict(expect=dict(xy=p, yx=q, ccw=int(signed_p > signed_q),
                                     cw=int(signed_p < signed_q)))
