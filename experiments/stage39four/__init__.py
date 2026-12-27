"""Four-state reference for settled word RTLIL outputs written as Verilog by Yosys."""

from itertools import product

QUAD = "01xz"
SHAPES = ((1, 1), (4, 3), (4, 4))


def choose(sel, yes, no):
    """Verilog ?: preserves equal bits, including equal high impedances."""
    if sel in "01":
        return yes if sel == "1" else no
    return "".join(a if a == b else "x" for a, b in zip(yes, no, strict=True))


def same(a, b):
    if any(x in "01" and y in "01" and x != y for x, y in zip(a, b, strict=True)):
        return "0"
    return "x" if set(a+b) & set("xz") else "1"


def lane(enable, old, data):
    # Truth table of (old & ~enable) | (data & enable). Unlike a mux,
    # equal ones with an unknown enable yield X, and Z never passes through.
    if enable in "01":
        return (data if enable == "1" else old).replace("z", "x")
    return "0" if old == data == "0" else "x"


def expected(mode, writes, width, depth, rows):
    """Only '1' writes the array. Compute both feedback mux and FF enable behavior."""
    cells = ["x"*width for _ in range(depth)]
    q = held = "x"*width
    zero = "0"*width
    active = {"rising": "1", "falling": "0", "none": None}[mode]
    for pins in rows:
        rst, re, ra, we, wa, data, mask = pins
        r = None if "x" in ra or "z" in ra else int(ra, 2)
        w = None if "x" in wa or "z" in wa else int(wa, 2)
        raw = "x"*width if r is None else cells[r] if r < depth else zero
        if rst == active or we == "0" or (w is not None and w >= depth):
            enables = zero
        else:
            uncertain = (we != "1" or (active is not None and rst not in "01")
                         or (w is None and depth < (1 << len(wa))))
            strobes = mask if writes == "mask" else "1"*width
            enables = choose("x" if uncertain else "1", strobes, zero)
        merged = "".join(lane(*args) for args in zip(enables, raw, data, strict=True))
        new = choose(same(ra, wa), merged, raw)
        before, before_held = q, held
        q = zero if rst == active else choose(re, new, q)
        held = zero if rst == active else new if re == "1" else held
        if w is not None and w < depth:
            cells[w] = "".join(d if e == "1" else v for e, d, v in
                               zip(enables, data, cells[w], strict=True))
        yield pins, before, q, before_held, held


def stimuli(mode, writes, width, depth):
    idle = "1" if mode == "falling" else "0"
    reset = "0" if idle == "1" else "1"
    bits = max(1, (depth - 1).bit_length())
    first, last = "0"*bits, format(depth - 1, f"0{bits}b")
    zero, ones = "0"*width, "1"*width

    def row(re="1", ra=first, we="0", wa=first, data=zero, mask=ones, rst=idle):
        return rst, re, ra, we, wa, data, mask

    # Startup, hold across a write, unknown write control with equal ones,
    # reread to distinguish the forwarded value from the retained array.
    yield row()
    yield row("0", first, "1", first, ones)
    yield row()
    yield row(we="x", data=ones)
    yield row()
    if width == 1:
        # Plant the old bit. Read with unequal addresses so Z survives.
        # Each trial later holds the result and rereads the simulated array.
        for read in ("01", "xz"):
            if read == "xz":
                yield row(we="1", data=ones)
                yield row("x", first, "1", first, zero)
            for old, rst, re, ra, we, wa, data, mask in product(
                    QUAD, QUAD if mode != "none" else idle, read, QUAD,
                    QUAD, QUAD, QUAD, QUAD if writes == "mask" else ones):
                yield row("0", first, "1", first, old)
                yield row(wa="1")
                yield row(re, ra, we, wa, data, mask, rst)
                yield row("0")
                yield row(wa="1")
        return

    # Uninitialized tail, partial writes, changed inputs under stalls, reset
    # priority, then every pair of known/unknown addresses and a final scan.
    yield row("1", last, "1", last, "1010", "0101")
    yield row("1", last, "1", last, "01xz", "01xz")
    yield row("0", first, "1", last, "0x1z")
    yield row("1", last, "0", first)
    yield row("0", first, "1", last, ones, ones, reset)
    yield row("1", last)
    addresses = ["".join(x) for x in product(QUAD, repeat=bits)]
    for ra, wa in product(addresses, repeat=2):
        yield row("1", ra, "1", wa, "x1z0", "11xz")
        yield row("0", wa, "1", ra, "0110", "1010")
        yield row("1", wa, "z", ra, "1101", "xz01")
    for addr in addresses:
        yield row(ra=addr)
    yield row(we="1", data=ones)
    yield row("x", first, "1", first, zero)
    yield row("z", last)
    yield row("0")
    yield row()
