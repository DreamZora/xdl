"""Ordinary Xumi generated at a fixed width and a fixed pipeline schedule."""
from pathlib import Path


HERE = Path(__file__).resolve().parent
CONFIGS = (("2", False), ("4", False), ("4", True), ("6", True), ("8", True),
           ("9", True), ("8x9", True))


def stages(width, radix):
    if width not in (32, 65) or radix not in {r for r, _ in CONFIGS}:
        raise ValueError("unsupported width or radix")
    stride = 1
    sizes = [int(x) for x in radix.split("x")]
    while stride < width:
        size = sizes.pop(0) if len(sizes) > 1 else sizes[0]
        yield stride, size
        stride *= size


def _concat(code, bits, lo=0):
    if len(bits) == 1:
        return bits[0]
    mid = len(bits)//2
    low = _concat(code, bits[:mid], lo)
    high = _concat(code, bits[mid:], lo+mid)
    name = f"hits_{lo+len(bits)-1}_{lo}"
    code.append(f"        let {name} = cat({high}, {low})")
    return name


def _two(bits):
    """At least two occupied child regions. A pair can straddle either half."""
    if len(bits) < 2:
        return []
    mid = len(bits)//2
    a, b = bits[:mid], bits[mid:]
    return _two(a) + _two(b) + [f"(({' | '.join(a)}) & ({' | '.join(b)}))"]


def latency(width, radix, fused):
    return len(list(stages(width, radix))) + int(not fused)


def source(width, radix, fused, *, early=False):
    """Right-aligned groups leave a possible short region at the low end."""
    plan = list(stages(width, radix))
    code = [
        f"// Fixed width, radix {radix}, latency {latency(width, radix, fused)} rising edges from acceptance.",
        f"module Probe[W: pos = {width}](",
        "    in clk: clock, in req: uint[W] @pipe,",
        "    out selected: uint[W] @pipe, out valid: bit @pipe, out multiple: bit @pipe",
        f") where W == {width} {{",
        "    domain pipe = rising(clk) reset none",
        "    sync pipe {",
    ]
    updates = []

    def register(name, expr, kind="bit"):
        code.append(f"        reg {name}: {kind}")
        updates.append(f"        next {name} = {expr}")
        return name

    register("entry", "req", "uint[W]")
    any_bits = [f"bit_at(entry, {i})" for i in range(width)]
    many = {}
    for level, (step, size) in enumerate(plan, 1):
        code.append(f"        // Occupancy of up to {step * size} adjacent bits ending at each index.")
        prior, prior_many = any_bits, many
        combine = fused and level == len(plan)
        any_bits, many = [], {}
        for i in range(width):
            ends = list(range(i, max(-1, i-step*size), -step))
            parts = [prior[j] for j in ends]
            term = " | ".join(parts)
            any_bits.append(term if combine else register(f"p{level}_{i}", term))
            if (width-i-1) % (step*size) == 0 and i > 0:
                terms = [prior_many[j] for j in ends if j in prior_many] + _two(parts)
                expr = " | ".join(terms)
                many[i] = expr if combine else register(f"m{level}_{i}", expr)
    # If no lower bit is occupied, a hit in the window ending at i can only be i.
    hit_windows = prior if fused else any_bits
    hits = [hit_windows[0]] + [f"({a} & !({b}))" for a, b in zip(hit_windows[1:], any_bits)]
    wiring = []
    register("picked", _concat(wiring, hits), "uint[W]")
    register("any_r", any_bits[-1])
    multiple = many[width-1]
    if not early:
        multiple = register("many_r", multiple)
    code.extend(["", *wiring, "", *updates, "", "        drive selected = picked", "        drive valid = any_r",
                 f"        drive multiple = {multiple}", "    }", "}"])
    return "\n".join(code) + "\n"
