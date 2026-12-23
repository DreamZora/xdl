"""Combinational oracles. Exhaust W=1 and W=2, sample boundaries at W=8."""

from itertools import product


def cases():
    # Highest set bit wins. A request of zero has no winner and reports index 0.
    yield "encoder", {}, [
        ({"req": req}, {"valid": int(bool(req)), "index_out": max(0, req.bit_length() - 1)})
        for req in range(16)
    ]

    for w in (8, 1, 2):
        params = {} if w == 8 else {"W": w}
        modulus = 1 << w
        values = range(modulus) if w <= 2 else (0, 1, 2, 127, 128, 255)
        mux, adder, alu = [], [], []
        for a, b in product(values, repeat=2):
            for sel, result in enumerate((a, b)):
                mux.append((dict(a=a, b=b, sel=sel), dict(y=result)))
            for cin in (0, 1):
                carry, low = divmod(a + b + cin, modulus)
                adder.append((dict(a=a, b=b, cin=cin), dict(sum_out=low, carry=carry)))
            for op, result in enumerate((a + b, a - b, a ^ b, a & b)):
                alu.append((dict(a=a, b=b, op=op), dict(y=result % modulus)))
        yield "mux", params, mux
        yield "adder", params, adder
        yield "alu", params, alu
