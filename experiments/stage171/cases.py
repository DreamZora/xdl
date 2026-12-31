"""Fixed receiver-side configurations and independent edge-level predictions."""
from dataclasses import dataclass
from pathlib import Path
from random import Random

from experiments.hdl_history.__main__ import CASES, samples

ROOT = Path(__file__).resolve().parents[2]
SOURCES = {"Trial": ROOT / "experiments/hdl_history/Trial.xum",
           "Blink": ROOT / "examples/blink/compare/Blink.xum",
           "framed": Path(__file__).with_name("framed.xum")}
HISTORY = dict(CASES, deep=(7, 4, False), odd=(17, 3, True))
BLINK = dict(minimum=(4, 2), third=(12, 2), power=(80, 5),
             nominal=(50_000_000, 2), high=((1 << 64) + 4, 2))

# The last three low 64-bit residues would all be accepted by a narrowed caller.
REJECT = (
    ("Trial", {"W": 0}, "E_PARAM"),
    ("Trial", {"EXTRA": -1}, "E_PARAM"),
    ("Trial", {"TAG_MSB": 2}, "E_PARAM"),
    ("Blink", {"CLK_HZ": 10, "BLINK_HZ": 2}, "E_DIV"),
    ("Blink", {"BLINK_HZ": 0}, "E_PARAM"),
    ("framed", {"W": 16}, "E_CONSTRAINT"),
    ("framed", {"W": 15, "FRAME": 8}, "E_PARAM"),
    ("Trial", {"W": (1 << 64) + 8}, "E_RANGE"),
    ("Trial", {"TAG_MSB": (1 << 64) + 1}, "E_PARAM"),
    ("Blink", {"CLK_HZ": (1 << 64) + 12, "BLINK_HZ": 3}, "E_DIV"),
)


def blink(clk_hz, blink_hz):
    """Count elapsed edges since the most recent reset, not internal counter wraps."""
    half, remainder = divmod(clk_hz, 2 * blink_hz)
    if remainder or not half:
        raise ValueError((clk_hz, blink_hz))
    led = 0
    for edge in range(1, 130):
        reset = edge in (1, 33, 70)
        row = {"inputs": {"rst": int(reset)}}
        if edge != 1:
            row["before"] = {"led": led}
        if reset:
            origin = edge
        led = ((edge - origin) // half) % 2
        row["expect"] = {"led": led}
        yield row


def frames(width):
    rng = Random(171)
    data = [(1, 1), (0, 1 << (width-1)), (0, (1 << width)-1), (0, 0)]
    data.extend((int(i == 14), rng.getrandbits(width)) for i in range(32))
    last = 0
    for i, (rst, value) in enumerate(data):
        row = {"inputs": {"rst": rst, "d": value}}
        if i:
            row["before"] = {"q": last}
        last = 0 if rst else value
        row["expect"] = {"q": last}
        yield row


@dataclass
class Case:
    name: str
    top: str
    params: dict
    inputs: dict
    outputs: dict
    rows: list
    flops: int
    notice: bool = False


def cases():
    for name, (width, extra, high) in HISTORY.items():
        yield Case(name, "Trial", dict(W=width, EXTRA=extra, TAG_MSB=high),
                   dict(clk=1, rst=1, flush=1, en=1, valid=1, data=width), dict(frame=width + 1),
                   list(samples(width, extra, high)), (width + 1) * (extra + 1))
    for name, (clock, hz) in BLINK.items():
        half = clock // (2 * hz)
        yield Case(name, "Blink", dict(CLK_HZ=clock, BLINK_HZ=hz),
                   dict(clk=1, rst=1), dict(led=1), list(blink(clock, hz)),
                   1 + max(1, (half - 1).bit_length()))
    for name, width in (("listed", 8), ("unlisted", 16)):
        yield Case(name, "framed", dict(W=width - 1, LIMIT=16), dict(clk=1, rst=1, d=width),
                   dict(q=width), list(frames(width)), width, notice=(width == 16))


def pair(left, right):
    def join(a, b):
        return {prefix + k: v for prefix, data in (("a_", a), ("b_", b))
                for k, v in data.items() if k != "clk"}

    rows = [{k: join(a[k], b[k]) for k in a} for a, b in zip(left.rows, right.rows, strict=True)]
    return Case("pair", "Trial", {}, {"clk": 1, **join(left.inputs, right.inputs)},
                join(left.outputs, right.outputs), rows, left.flops + right.flops)
