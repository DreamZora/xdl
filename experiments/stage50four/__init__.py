"""Independent binary completions and classification of partial products."""
from hashlib import sha256
from itertools import product

from ..rtl_map.audit import require


def pairs(a, b):
    for digits in product("01x", repeat=a+b):
        yield "".join(digits[:a]), "".join(digits[a:])


def completions(word):
    for bits in product(*("01" if b == "x" else b for b in word)):
        value = int("".join(bits), 2)
        yield value, value - 2**len(word) if bits[0] == "1" else value


def consensus(left, right):
    """Intersect possible values per bit, independently of the circuit."""
    width = len(left)+len(right)
    samples = []
    for (u, s), (v, t) in product(completions(left), completions(right)):
        samples.append((u*v, (s*t) % (1 << width)))

    def intersect(values):
        return "".join("x" if len(set(column)) > 1 else column[0]
                       for column in zip(*(f"{v:0{width}b}" for v in values), strict=True))
    return tuple(intersect(values) for values in zip(*samples, strict=True))


def behavioral(pair, exact):
    if "x" in "".join(pair):
        return ("x"*len(exact[0]),)*2
    return exact


def fingerprint(rows):
    return sha256("".join(" ".join(row)+"\n" for row in rows).encode()).hexdigest()


def classify(pairs, exact, observed):
    def empty():
        return dict(extra_x_bits=0, extra_x_rows=0, first_extra=None, first_behavior=None,
                    behavior_differences=0, all_x_rows=0, unknown_bits=0)
    stats = {"unsigned": empty(), "signed": empty()}
    for n, (pair, expected, row) in enumerate(zip(pairs, exact, observed, strict=True), 1):
        reference = behavioral(pair, expected)
        for report, want, raw, got in zip(stats.values(), expected, reference, row, strict=True):
            require(len(got) == len(want) and set(got) <= set("01x"), f"invalid product {got}")
            for index, (e, g) in enumerate(zip(want, got, strict=True)):
                if g != "x" and g != e:
                    kind = "false certainty" if e == "x" else "wrong value"
                    raise ValueError(f"{kind} at {n}, {pair}, bit {len(got)-index-1}: {want}, {got}")
            require("x" in raw or want == got, f"lost known product at {n}: {want}, {got}")
            delta = got.count("x") - want.count("x")
            report["unknown_bits"] += got.count("x")
            report["all_x_rows"] += int(set(got) == {"x"})
            diff = dict(row=n, a=pair[0], b=pair[1], exact=want, behavior=raw, got=got)
            if delta:
                report["extra_x_bits"] += delta
                report["extra_x_rows"] += 1
                report["first_extra"] = report["first_extra"] or diff
            if raw != got:
                report["behavior_differences"] += 1
                report["first_behavior"] = report["first_behavior"] or diff
    return stats


def boundary_pairs(a, b):
    """Probe all positions separately and in dispersed triples near the carry cutoff."""
    def edges(width):
        return ("0"*width, "0"*(width-1)+"1", "1"*width, "1"+"0"*(width-1),
                "0"+"1"*(width-1), ("01"*width)[:width], ("10"*width)[:width])

    seen = dict.fromkeys(product(edges(a), edges(b)))
    seen["x"*a, "0"*b] = None
    seen["0"*a, "x"*b] = None
    for left, right in product(edges(a)[2:], edges(b)[2:]):
        for i in range(a+b):
            for changes in ((i,), (i, (i+2) % (a+b), (i+a) % (a+b))):
                bits = list(left+right)
                for position in changes:
                    bits[position] = "x"
                seen["".join(bits[:a]), "".join(bits[a:])] = None
    return list(seen)
