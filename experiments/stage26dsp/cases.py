"""Reuse the two public oracles and their original first divergent pin values."""

from difflib import ndiff
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from ..baselines import fir
from ..legacy_release import ROOT as V1
from ..video import CASE, SOURCES, oracle
from ..video.__main__ import FAULTS
from ..stage8b.storage.oracle import word

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
NUMERIC = "std$numeric$$"


def corpus(name):
    if name == "video":
        rows, frames = oracle.suite()
        detail = oracle.coverage(rows, frames)
        case = CASE
        faults = FAULTS
        sources = SOURCES
    else:
        def masked(data):
            return {k: word(v, (1 << fir.OUTPUTS[k])-1) for k, v in data.items()}

        case = SimpleNamespace(top="Fir5", name="Fir5", ports=(fir.INPUTS, fir.OUTPUTS))
        vectors, detail = fir.suite()
        rows = [dict(inputs=p, before=masked(b) if i else None, after=masked(a))
                for i, (p, a, b) in enumerate(vectors)]
        sources = fir.SOURCES
        faults = {}
        for label, (src, old, new, (i, phase, pin, want, got)) in fir.FAULTS.items():
            width = fir.OUTPUTS[pin]
            faults[label] = src, old, new, (i, phase, pin, f"{want:0{width}b}", f"{got:0{width}b}")
    details = dict(samples=len(rows), coverage=detail,
                   sha256=sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest())
    return SimpleNamespace(name=name, case=case, rows=rows, details=details,
                           sources=tuple(V1 / path for path in sources), faults=faults)


def fault_edit(data, fault, migrated):
    src, old, new, expected = data.faults[fault]
    if migrated and data.name == "fir":
        if fault == "reversed":
            old, new = (s.replace("= Mul8(", "= M.Mul8(") for s in (old, new))
        elif fault == "zero_extend":
            old, new = "ext1.sign_ext", "ext1.zero_ext"
        elif fault == "wrap":
            old, new = "clip.saturated", "clip.low_bits"
        elif fault == "round_half_up":
            src, old, new = "XRoundEven.xum", "sticky | bit_at(whole, 0)", "1"
    return src, old, new, expected


def graph(name, migrated):
    if name == "fir":
        top = "Fir5"
        children = {f"m{i}": "dsp$multiply$$Mul8" if migrated else "Mul8" for i in range(5)}
        if migrated:
            children.update({f"ext{i}": NUMERIC + "XExtend$W$16$E$3" for i in range(5)})
            children.update(rounded=NUMERIC + "XRoundEven$W$19$F$7", clip=NUMERIC + "XNarrow$W$13$N$8")
    else:
        top = "VideoEdge"
        children = dict(window="Window$W$7$H$5$P$8", stage="Elastic$W$15")
        if migrated:
            children["window"] = "video$rows$$" + children["window"]
            children["stage"] = "stream$flow$$" + children["stage"]
            children.update({k: NUMERIC + "XExtend$W$8$E$3" for k in "nw n ne w e sw s se".split()})
    return {top: children, **{name: {} for name in children.values()}}


def edits(data):
    path = HERE / data.name
    old = data.sources[0].read_text().splitlines()
    new = (path / data.sources[0].name).read_text().splitlines()
    changes = list(ndiff(old, new))
    return dict(old_lines=len(old), new_lines=len(new),
                added=sum(line.startswith("+ ") for line in changes),
                removed=sum(line.startswith("- ") for line in changes),
                manifests={p.name: len(p.read_text().splitlines()) for p in sorted(path.iterdir())
                           if p.name.endswith((".xum", ".toml")) and p.stem != data.case.top})
