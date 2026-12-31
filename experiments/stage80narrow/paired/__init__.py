"""Blind replies preserved before validation. No submitted line is rewritten."""
from hashlib import sha256
from pathlib import Path

from xumi_tools.coverage import require
from ...narrow_fix import CURRENT
from ...stage5.runner import edit
from ...stage6a.oracle import vectors_text
from ...stage7a.runner import invoke, success
from ...stage7d.measure import digest
from ...stage13.replay import simulate
from ...stage22.hardware import FORMATS, replay
from ..hold.oracle import trace

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[1]) / "paired"
EXTRA = [sign*value for sign in (-1, 1) for value in
         (256, 257, 380, 381, 382, 383, 384, 385, 509, 510, 511, 512, 1024, 2047, 2048, 4064, 4094, 4095)]


def paired(out, compiler, orc):
    case, counts = trace(width=12, extra=EXTRA)
    stimulus = vectors_text(case)
    data = dict(samples=len(case.vectors), counts=counts, vectors=sha256(stimulus.encode()).hexdigest(), cases={})
    for mode in ("direct", "library", "simplified"):
        work = out/("paired-"+mode)
        work.mkdir()
        source = (HERE/("direct.xdl" if mode == "direct" else "library.xdl")).read_text()
        if mode == "simplified":
            source = edit(source, "excess ? narrow.saturated : slice(balance, 7, 0)", "narrow.saturated")
        path = work/"CreditDelta.xdl"
        path.write_text(source)
        (work/"vectors.jsonl").write_text(stimulus)
        args = ["CreditDelta.xdl"]
        graph = {"CreditDelta": {}}
        if mode != "direct":
            (work/CURRENT.name).write_bytes(CURRENT.read_bytes())
            args += ["--lib", CURRENT.name]
            graph = {"CreditDelta": dict(narrow="XNarrow$W$13$N$8"), "XNarrow$W$13$N$8": {}}
        engines = {name: simulate(work, [binary, *args], name, case, None)
                   for name, binary in (("interpreter", compiler), ("orc", orc))}
        costs = {}
        for fmt in FORMATS:
            text = success(invoke(work, [compiler, *args], "--emit", fmt))
            costs[fmt] = replay(work, case, graph, fmt, text, None, case.state_bits)
            require(costs[fmt]["ready_depth"] is None, mode)
        data["cases"][mode] = dict(engines=engines, cost=costs, source=digest(path),
                                   bytes=path.stat().st_size, lines=len(source.splitlines()),
                                   fixes=None if mode == "simplified" else 0)
    return data
