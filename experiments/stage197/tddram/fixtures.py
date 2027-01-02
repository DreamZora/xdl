"""Freeze the logical cases independently of any physical data."""
ORIGINAL = (0x0962, 0xA6C5, 0x62D9, 0x83B2)
LABELS = tuple(f"plane{i}" for i in range(7))
CHECKS = ("zero", "ones", "low", "high", "affine", "restore")
PADS = dict(a=2, b=3, c=4, d=5, y=10, q1=11, q2=12, q3=13, clk=34, we=17)
for bus, pins in (("di", (18, 19, 23, 27)), ("wa", (28, 29, 30, 31))):
    PADS.update({f"{bus}[{i}]": value for i, value in enumerate(pins)})


def tables(case):
    if case == "zero":
        return (0,)*4
    if case == "ones":
        return (0xffff,)*4
    if case == "affine":
        return tuple(sum(((11*r+5) >> b & 1) << r for r in range(16)) for b in range(4))
    if case in LABELS:
        return tuple(word ^ sum((((4*r+b+1) >> LABELS.index(case)) & 1) << r for r in range(16))
                     for b, word in enumerate(ORIGINAL))
    if case in ("first", "restore"):
        return ORIGINAL
    if case == "low":
        return (ORIGINAL[0] ^ 1, *ORIGINAL[1:])
    if case == "high":
        return (*ORIGINAL[:3], ORIGINAL[3] ^ 0x8000)
    raise ValueError(case)
