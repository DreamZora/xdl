"""Independent per-bit model for uninitialized state passing through named functions."""
from collections import Counter
from itertools import product
from pathlib import Path
from random import Random

HERE = Path(__file__).resolve().parent
WIDTHS = (1, 3, 63, 64, 65, 127, 128, 129)
FROZEN = "ef9672ee2ea4bc830055faf1f48d13fc9f275b70bc3a4a0076bc79f4e9865007"
OLD = "e24ffbb671babaa8d94526d44e5a7aa085a803fbae7a3c16625a9920b899016b"
PORTS = ("clk", "rst", "data", "mask")


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def pins(name, w):
    inputs = dict(clk=1, rst=1, data=w, mask=w)
    if name == "Masked":
        return inputs, dict(prior=w, direct=w, library_value=w, changed=1)
    require(name == "Compose", name)
    inputs.update(distance=8, factor=3, incoming=2)
    return inputs, dict(prior=w, shifted=w, packed_word=w+3, approved=1,
                        first_mode=1, product=w+3, wrapped=w)


def word(n, w):
    return format(n % (1 << w), f"0{w}b")


def signed(bits):
    value = int(bits, 2)
    return value - (1 << len(bits)) if bits[0] == "1" else value


def replace(prior, data, mask):
    """Select bits directly, without performing XOR on an unknown input."""
    bits = []
    changed = set()
    for old, new, chosen in zip(prior, data, mask, strict=True):
        bits.append(new if chosen == "1" else old)
        if chosen == "1":
            changed.add("x" if old == "x" else str(int(old != new)))
    flag = "1" if "1" in changed else "x" if "x" in changed else "0"
    return "".join(bits), flag


def composition(prior, row):
    w = len(prior)
    incoming = word(row["incoming"], 2)
    # Choose between the incoming encoding and Mode.Final (10).
    if prior[-1] == "x":
        mode = "".join(x if x == y else "x" for x, y in zip(incoming, "10", strict=True))
    else:
        mode = incoming if prior[-1] == "1" else "10"
    # Verilog equality can rule out 00 on a definite mismatch. The range
    # comparison used for validity stays unknown for a partially known code.
    head = "0" if "1" in mode else "x" if "x" in mode else "1"
    valid = "x" if "x" in mode else str(int(mode != "11"))
    k = min(row["distance"], w)
    moved = prior[0]*k + prior[:w-k]
    if "x" in moved:
        multiplied, incremented = "x"*(w+3), "x"*w
    else:
        multiplied = word(signed(moved) * signed(word(row["factor"], 3)), w+3)
        incremented = word(int(moved, 2) + 1, w)
    return dict(prior=prior, shifted=moved, packed_word=mode+head+moved, approved=valid,
                first_mode=head, product=multiplied, wrapped=incremented)


def transactions(w):
    full, sign = (1 << w)-1, 1 << (w-1)
    # data, mask, distance, factor, incoming, reset
    yield sign, sign, 0, 7, 3, 0
    yield 0, 0, w, 7, 1, 0
    yield 1, sign | 1, w-1, 4, 3, 0
    yield full, full, w+1, 3, 0, 0
    yield full, 0, 1, 7, 0, 0
    yield full, full, 255, 5, 2, 1
    yield 0, 0, 0, 2, 1, 0
    rng = Random(78000+w)
    for i, (dist, opcode) in enumerate(product((0, 1, w-1, w, w+1, 255), range(4))):
        yield (rng.getrandbits(w), rng.getrandbits(w), dist, i % 8, opcode, 0)
    if w <= 3:
        # First establish each exact old word. Inspect the combination before
        # committing the second update, including idempotent and all-masked writes.
        for old, new, mask in product(range(1 << w), repeat=3):
            yield old, full, 0, 1, 0, 0
            yield new, mask, old, new, mask % 4, 0


def vectors(name, w):
    prior = "x" * w
    rows = []
    counts = Counter()
    for d, m, k, f, op, rst in transactions(w):
        for clk in (0, 1, 0):
            inputs = dict(clk=clk, rst=rst, data=d, mask=m)
            data, mask = word(d, w), word(m, w)
            if clk:
                prior = "0"*w if rst else replace(prior, data, mask)[0]
            if name == "Masked":
                direct, changed = replace(prior, data, mask)
                outputs = dict(prior=prior, direct=direct, library_value=direct, changed=changed)
                counts["changed_"+changed] += 1
            else:
                inputs.update(distance=k, factor=f, incoming=op)
                outputs = composition(prior, inputs)
                counts["approved_"+outputs["approved"]] += 1
                counts["mode_"+outputs["packed_word"][:2]] += 1
                if "x" in prior and "x" not in outputs["shifted"]:
                    counts["recovered_by_shift"] += 1
            counts["reset_edges"] += clk*rst
            if "x" in prior:
                counts["unknown"] += 1
                if prior != "x"*w:
                    counts["partial"] += 1
            rows.append((inputs, outputs))
    return rows, dict(counts)
