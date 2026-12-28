"""Use independent per-bit stimuli, including each individual bit and every adjacent pair."""

from pathlib import Path

from ..rtl_map.audit import require
from ..stage5.runner import edit
from ..stage7d.measure import digest
from ..stage22.cases import LIB, pick
from ..stage22.project import prepare
from .tree import generate

WIDTHS = (1, 2, 3, 8, 17, 32, 64, 65, 97, 128)
ORIGINAL = LIB / "XFirstOne.xdl"
PREFIX = Path(__file__).with_name("prefix") / "XFirstOne.xdl"
FAULT = (1, "after", "selected", 1, 3)


def plans():
    for w in WIDTHS:
        for variant in ("original", "prefix", "tree"):
            yield w, variant, False
    for variant in ("original", "prefix", "tree"):
        yield 65, variant, True


def samples(w):
    # Reuse all stage 22 vectors, including the original fault trigger.
    case = pick(w)
    full = (1 << w) - 1
    for i in range(w):
        one = 1 << i
        for req in (one, (3 << i) & full, one | (1 << (w - 1))):
            case.vectors.append((dict(prior=0, replacement=req, mask=full),
                                 dict(selected=one, valid=1, multiple=int(req != one), changed=1)))
    return case


def load(work, binary, case, variant, bad, *, rc1=False):
    cmd, sources, _ = prepare(work, binary, case, "group", rc1=rc1)
    path = work / ORIGINAL
    if variant == "prefix":
        path.write_bytes(PREFIX.read_bytes())
    elif variant == "tree":
        path.write_text(generate(case.params["W"]))
    elif variant != "original":
        raise ValueError(variant)
    if bad:
        before = "req ^ rest" if variant != "tree" else f"word{case.params['W']//2}"
        path.write_text(edit(path.read_text(), "drive selected = " + before, "drive selected = req"))
        require(case.vectors[0][1][FAULT[2]] == FAULT[3], "missing fault trigger")
    sources[str(ORIGINAL)] = digest(path)
    return cmd, sources, FAULT if bad else None
