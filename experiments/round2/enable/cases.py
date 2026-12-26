"""Inputs and failure oracles independent of the candidate's elaboration."""
from hashlib import sha256
from types import SimpleNamespace

from ...baselines import fir, fixed
from ...stage6a.oracle import load_cases, vectors_text
from ...syntax.verify_rtl import ROOT

HASHES = {
    "examples/dsp/Fir5.xdl": "f04fd7c5081ebf2843156328d69d59684cd123da8e8f9b3729fabf455f5e8584",
    "examples/dsp/FixedPipe.xdl": "d467a0d3ef489d853ce5d1750975701f79e3538a6088c391812190d35d1d49d4",
    "examples/mac/Mul8.xdl": "2f4ccc6b55942ab8fe3f1dea42e87b79e1151f58062c8de39dace792b4f1c091",
    "examples/counter/next.xdl": "95fb9bd589748d6eb309652903da24bc3ffaca86af27e990a57037ac4bf21134",
}
VECTORS = {
    "Fir5": "21cd5727865b22bad0ad22936bb2b51cd6e9994515863524b7d15f4a5adf314e",
    "FixedPipe": "1b7517852326d85fcb54837e883e4743320f7bb0c505d43db47f52fc19a7cbc5",
    "Counter": "6ccec49d23ccf97446107ad16d5144a8da54395f75f07b7e14737bf9a017d029",
}
FIRST = {
    "Fir5": {"idle_update": (4, "after", "acc", 517824, 8787),
             "miss_clear": (16, "after", "acc", 0, 12928)},
    "FixedPipe": {"blocked_update": (5, "after", "y", 0, 2)},
    "Counter": {"early_enable": (2, "after", "value", 0, 1)},
}


def control():
    # Three directed samples before an unchanged 6a run, starting again at reset.
    frozen = next(c for c in load_cases() if c.top == "Counter" and not c.params)
    stream = [(dict(rst=r, clear=0, enable=e), dict(value=v))
              for r, e, v in [(1, 0, 0), (0, 0, 0), (0, 1, 1)]] + list(frozen.vectors)
    rows = [(p, a, stream[i-1][1] if i else dict(value=0))
            for i, (p, a) in enumerate(stream)]
    return rows, {}


CONTROL = SimpleNamespace(INPUTS=dict(rst=1, clear=1, enable=1), OUTPUTS=dict(value=4),
                          GRAPH={"Counter": {}}, SOURCES=("examples/counter/next.xdl",),
                          suite=control)
CASES = {"Fir5": fir, "FixedPipe": fixed, "Counter": CONTROL}


def inputs(top):
    source = CASES[top]
    for path in source.SOURCES:
        if sha256((ROOT / path).read_bytes()).hexdigest() != HASHES[path]:
            raise ValueError(f"source changed: {path}")
    rows, _ = source.suite()
    text = vectors_text(SimpleNamespace(vectors=rows))
    if sha256(text.encode()).hexdigest() != VECTORS[top]:
        raise ValueError(f"trace changed: {top}")
    for i, phase, pin, want, got in FIRST[top].values():
        if phase != "after" or rows[i-1][1][pin] != want or want == got:
            raise ValueError(f"invalid counterexample: {top} {pin}")
    return source, rows
