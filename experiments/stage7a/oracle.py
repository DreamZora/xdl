"""Stage 2 hierarchy stimuli. No compiler output is used to construct expected values."""

from dataclasses import dataclass
from hashlib import sha256
from itertools import repeat
import json

from ..stage5.oracle import Case
from ..stage5.runner import edit
from ..syntax.check_instances import WIDTHS, bank, testbench
from ..syntax.verify_rtl import ROOT

EXAMPLES = ROOT / "examples"
PAIR = EXAMPLES / "hierarchy/Pair.xum"
LANE = EXAMPLES / "hierarchy/Lane.xum"
COUNTER = EXAMPLES / "counter/next.xum"
BANK_EDGES = 66131
# The stage 2 four-snapshot sequence, then the two remaining edits from
# measure_project. Reset each snapshot independently, including the final undo.
SNAPSHOTS = (("small", 4, 1, False), ("base", 8, 1, False),
             ("leaf", 8, 2, False), ("undo", 4, 1, False),
             ("enable", 8, 1, True), ("width", 16, 1, False))
FAULT = "sample 2 phase=after signal=a expected=1 actual=0"
DIGEST = "81ebf0975b7d00a5836801b34abf519159a979d7ea95711f6453fb59bbaa565a"


@dataclass(frozen=True)
class Pair:
    name: str
    case: Case
    source: str
    leaf: str


def pair_vectors(width, stride, invert):
    a = b = 0
    for i in range(530):
        inputs = dict(rst=int(i in (0, 526)), en_a=int(i % 3 != 0), en_b=int(i % 2 == 0))
        old = dict(a=a, b=b)
        if inputs["rst"]:
            a = b = 0
        else:
            if inputs["en_a"] ^ invert:
                a = (a + stride) % (1 << width)
            if inputs["en_b"]:
                b = (b + stride) % (1 << (2 * width))
        yield inputs, dict(a=a, b=b), old


def pairs():
    for name, width, stride, invert in SNAPSHOTS:
        case = Case(PAIR, "Pair", {"W": width}, tuple(pair_vectors(width, stride, invert)))
        top = PAIR.read_text()
        if invert:
            top = edit(top, "run = en_a", "run = !en_a")
        leaf = edit(COUNTER.read_text(), "count +% 1", f"count +% {stride}")
        yield Pair(name, case, top, leaf)


def bank_inputs():
    """Same 64 enables as check_instances.testbench, including the long wrap."""
    all_on = (1 << 64) - 1
    yield 1, all_on
    yield from repeat((0, 1 << 16), 5)
    for lane in range(64):
        yield 0, 1 << lane
    for _ in range(260):
        yield 0, 0x5555555555555555
        yield 0, 0xAAAAAAAAAAAAAAAA
    yield 0, 0
    yield 1, all_on
    yield 0, 0
    yield from repeat((0, 1 << 17), 65537)
    yield 1, 0


def bank_samples():
    # Stream expected values so the 64-port test never retains 66k output maps.
    names = [f"q{i}" for i in range(64)]
    values = [0] * 64
    old = None
    for sample, (rst, mask) in enumerate(bank_inputs(), 1):
        if rst:
            values = [0] * 64
        while mask and not rst:
            lane = mask.bit_length() - 1
            values[lane] = (values[lane] + 1) % (1 << WIDTHS[lane])
            mask ^= 1 << lane
        after = dict(zip(names, values))
        yield dict(sample=sample, before=old, after=after)
        old = after


def fingerprint():
    # Pin the independent stimulus, both source edits and the historical Bank bench.
    data = [(p.name, p.source, p.leaf, p.case.params, p.case.vectors) for p in pairs()]
    data += [LANE.read_text(), bank(), testbench(), WIDTHS, list(bank_inputs())]
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
