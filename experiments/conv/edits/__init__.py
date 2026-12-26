"""N3 edit workload. Keep a constant input stream through one complete output tile."""
from fractions import Fraction

from ...stage5.runner import edit
from ...stage7d.long_session import encode

QUANT = "Quant.xdl"
QUEUE = "TileQueue.xdl"
MUL = "Mul8.xdl"
QUANT_CONE = {"Conv", "Writeback", "Quant"}
QUEUE_CONE = {"Conv", "TileQueue"}
MUL_CONE = {"Conv", "TinyTpu", "Array4", "Pe", "Mul8"}
SAMPLES = 150


def stimulus():
    row = dict(valid_in=1, a_in=0x04030201, b_in=0x08070605, ready_out=1)
    return "".join(encode(dict(inputs=dict(row, rst=int(i == 0)))) + "\n"
                   for i in range(SAMPLES))


def duplicate(source):
    """Write a second copy of act0, reading slot 1 from that copy only."""
    changes = [
        ("ram act0: uint[32] depth 2", "ram mirror: uint[32] depth 2"),
        ("port a0 = read_now(act0, front)",
         "port copy0 = read_now(mirror, front)\n"
         "        let selected = bit_at(front, 0) ? copy0 : a0"),
        ("write act0(fill, a, w0)", "write mirror(fill, a, w0)"),
    ]
    for pin, add in changes:
        source = edit(source, pin, pin + "\n        " + add)
    if source.count("slice(a0,") != 4:
        raise ValueError("expected four row reads from bank act0")
    return source.replace("slice(a0,", "slice(selected,")


def steps(files):
    """Each edit changes one file. Failed edits must not poison the last valid plan."""
    bias = files | {QUANT: edit(files[QUANT], "lane == 0 ? 128", "lane == 0 ? 384")}
    high = edit(bias[QUANT], "? 384", "? 17179869184")
    yield "bias", bias, QUANT_CONE
    yield "bad_bias", bias | {QUANT: high}, ("E_RANGE", QUANT, "17179869184")
    yield "fix_bias", bias, set()
    yield "undo_bias", files, QUANT_CONE

    extra = files | {QUEUE: duplicate(files[QUEUE])}
    invalid = edit(extra[QUEUE], "read_now(mirror,", "read_now(absent,")
    yield "mirror", extra, QUEUE_CONE
    yield "bad_bank", extra | {QUEUE: invalid}, ("E_RAM", QUEUE, "absent")
    yield "fix_bank", extra, set()
    yield "undo_bank", files, QUEUE_CONE

    flip = edit(files[MUL], "low_half +% high_half", "high_half +% low_half")
    yield "shared", files | {MUL: flip}, MUL_CONE
    yield "undo_shared", files, MUL_CONE


def check_tile(trace, adjusted):
    """Compute sums from lane number alone. All K terms equal (r+1)*(c+5)."""
    expected = []
    for r in range(4):
        for c, bias in enumerate((384 if adjusted else 128, -128, 127, -127)):
            value = 27 * (r+1) * (c+5)
            q = round(Fraction((value + bias)*3, 256))
            expected.append((5*r+c, value, q))
    if (len(trace) != SAMPLES+1 or
            trace[-1] != dict(engine="interpreter", status="ok", checked=0, samples=SAMPLES)):
        raise ValueError("incomplete trace or wrong engine")
    actual = []
    for i, sample in enumerate(trace[:-1], 1):
        if sample["sample"] != i or (sample["before"] is None) != (i == 1):
            raise ValueError(f"invalid sample {i}")
        out = sample["before"]
        if out and out["valid_out"]:
            actual.append((out["out_addr"], out["out_sum"], out["out_value"]))
    if actual != expected:
        raise ValueError(f"incorrect first tile: {actual}")
    return actual
