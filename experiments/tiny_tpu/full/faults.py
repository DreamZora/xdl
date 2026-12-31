"""Apply compiling Xumi edits and predict the entire faulty trace independently."""
from dataclasses import replace

from ...stage5.runner import edit
from ..oracle import ZERO, multiply, trace, unpack
from .oracle import OUTPUTS, vectors

# First visible C error. Case, cycle, row-major index, wanted, observed.
RESULTS = {
    "bad_sign": ("negate", 9, 0, -1, 127),
    "late_last": ("negate", 15, 15, -16, 0),
    "swap_rows": ("negate", 9, 0, -1, -5),
    "swap_columns": ("negate", 9, 0, -1, -2),
    "swap_axes": ("cancel", 9, 0, 0, 64516),
}


def mutate(work, mode):
    def change(module, before, after):
        path = work / f"{module}.xdl"
        path.write_text(edit(path.read_text(), before, after))

    if mode == "bad_sign":
        change("Input4", "slice(a_in, 7, 0)", "(slice(a_in, 7, 0) & 127)")
    elif mode == "late_last":
        change("TinyTpu", "inst inputs4", "reg prev: uint[32] = 0\n        inst inputs4")
        change("TinyTpu", "drive c_buf = results.c_buf",
               "next prev = slice(results.c_buf, 511, 480)\n"
               "        drive c_buf = cat(prev, slice(results.c_buf, 479, 0))")
    elif mode == "swap_rows":
        change("Controller4", "cat(w1, w0)", "cat(w0, w1)")
    elif mode == "swap_columns":
        for row in range(4):
            lo = row * 32
            first = f"slice(b_buf, {lo+7}, {lo})"
            second = f"slice(b_buf, {lo+15}, {lo+8})"
            sep = " : load_index == 1 ? "
            change("Controller4", first+sep+second, second+sep+first)
    elif mode == "swap_axes":
        change("Input4", "start ? transposed", "start ? a_in")
    else:
        raise ValueError(mode)


def operands(mode, a, b):
    if mode == "bad_sign":
        a = (a[0] & 127, *a[1:])
    elif mode == "swap_rows":
        b = b[4:8] + b[:4] + b[8:]
    elif mode == "swap_columns":
        b = tuple(b[r*4+c] for r in range(4) for c in (1, 0, 2, 3))
    elif mode == "swap_axes":
        a = tuple(a[r*4+c] for c in range(4) for r in range(4))
    elif mode != "late_last":
        raise ValueError(mode)
    return a, b


def changed_samples(mode):
    """Only the expected operands change. Keep the N0 pin values in the testbench."""
    result = visible = ZERO
    for sample in trace():
        if not sample.rst_n:
            result = visible = ZERO
        if sample.start:
            a, b = operands(mode, sample.a, sample.b)
            result = multiply(a, b)
            sample = replace(sample, a=a, b=b)
        # The delayed output register captures the previous edge's last word,
        # even on the next launch. A reset must clear both stages.
        last = visible[-1]
        visible = tuple(result[i] if sample.cycle == 9 + i//4 + i%4 else x
                        for i, x in enumerate(visible))
        c = (*visible[:-1], last) if mode == "late_last" else visible
        yield replace(sample, c=c)


def predictions(mode, rows):
    """Check both the earliest internal discrepancy and the first wrong matrix element."""
    changed, first, external = [], None, None
    samples = list(trace())
    if len(rows) != 2 * len(samples):
        raise ValueError("fault checks require the complete N0 trace")
    for n, (row, faulty) in enumerate(zip(rows, vectors(changed_samples(mode)), strict=True), 1):
        got = faulty["expect"]
        want = row["expect"]
        changed.append(dict(inputs=row["inputs"], expect=got))
        if first is None:
            for pin in OUTPUTS:
                if got[pin] != want[pin]:
                    first = (n, pin, want[pin], got[pin])
                    break
        if got["done"] != want["done"]:
            raise ValueError(f"{mode}: changed completion timing")
        if external is None and got["c_buf"] != want["c_buf"]:
            sample = samples[(n-1)//2]
            actual = unpack(got["c_buf"], 32)
            i = next(i for i in range(16) if sample.c[i] != actual[i])
            external = (sample.case, sample.cycle, i, sample.c[i], actual[i])
    if not first or external != RESULTS[mode] or len(changed) != len(rows):
        raise ValueError(f"{mode}: expected {RESULTS[mode]}, got {external}")
    return changed, first
