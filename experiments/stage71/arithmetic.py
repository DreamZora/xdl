"""All unsigned and two's-complement 3x5-bit products and 16 shift distances."""
from itertools import product
from types import SimpleNamespace

from ..baselines.runner import hardware
from ..stage6a.oracle import vectors_text
from ..stage7a.runner import invoke, success
from ..stage13.cases import Case
from ..stage52public.runner import simulate
from ..stage50hw.runner import word_hardware
from . import FORMATS, HERE, fingerprint, require


def vectors():
    for a, b, k in product(range(8), range(32), range(16)):
        signed = (a if a < 4 else a-8) * (b if b < 16 else b-32)
        yield (dict(a=a, b=b, k=k),
               dict(full_unsigned=a*b, full_signed=signed % 256, shifted=(signed >> k) % 256,
                    mask=255 if signed < 0 else 0))


def check(compiler, orc, work):
    work.mkdir()
    source = "Arithmetic.xdl"
    (work/source).write_bytes((HERE/source).read_bytes())
    case = Case("Arithmetic", {}, dict(a=3, b=5, k=4),
                dict(full_unsigned=8, full_signed=8, shifted=8, mask=8), list(vectors()))
    (work/"vectors.jsonl").write_text(vectors_text(case))
    engines = {name: simulate(work, [exe, source], name, case, None) for name, exe in
               (("interpreter", compiler), ("orc", orc))}
    require(engines["interpreter"] == engines["orc"], "arithmetic engine disagreement")
    results = {}
    for fmt in FORMATS:
        text = success(invoke(work, [compiler, source], "--emit", fmt))
        if fmt == "rtlil":
            results[fmt] = word_hardware(work, case, text, [(3, 5, 0), (3, 5, 1)], None)
            continue
        results[fmt] = hardware(work, SimpleNamespace(GRAPH=case.graph), case, fmt, text, None, 0)
    return dict(samples=len(case.vectors), vectors=fingerprint(case.vectors), engines=engines,
                hardware=results)
