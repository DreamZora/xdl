"""Predictions recorded independently of the interval evaluator."""
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SOURCES = {
    "examples/conv/Quant.xdl": "c6c9748b28bc44fed687a62f06f60bf39ffa5f96ea029bff020076c2677ce6bf",
    "examples/conv/Writeback.xdl": "c641d23720b3898dfb3f8290dc07174b6b5a2ba66e154011bb933defc7b0c8cf",
    "examples/dsp/FixedPipe.xdl": "d467a0d3ef489d853ce5d1750975701f79e3538a6088c391812190d35d1d49d4",
    "examples/mac/Mul8.xdl": "2f4ccc6b55942ab8fe3f1dea42e87b79e1151f58062c8de39dace792b4f1c091",
    "examples/counter/next.xdl": "95fb9bd589748d6eb309652903da24bc3ffaca86af27e990a57037ac4bf21134",
}
# Candidate target widths only. No editing or new rounding policy.
EXPECTED = {
    "interface_34": ("safe", 11),
    "interface_33": ("counterexample", 11),
    "layer_22": ("safe", 11),
    "layer_21": ("counterexample", 11),
    "layer_rounded": ("safe", 18),
    "direct_byte": ("counterexample", 18),
    "register_17": ("counterexample", 34),
    "reachable_17": ("safe", 34),
    "counter": ("intentional_wrap", 7),
    "address_local": ("unknown", 24),
    "address_job": ("safe", 24),
}


def frozen():
    for path, digest in SOURCES.items():
        if sha256((ROOT / path).read_bytes()).hexdigest() != digest:
            raise ValueError(f"{path}: source differs from be5cfb157fbe")
