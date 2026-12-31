"""Two pin-level oracles independent of Xumi, exported monitors and the emitted RTL."""
from dataclasses import dataclass
from pathlib import Path

from experiments.hdl_history.__main__ import samples

HERE = Path(__file__).resolve().parent


@dataclass
class Case:
    top: str
    child: Path
    inputs: dict
    outputs: dict
    rows: list
    rules: tuple
    flops: int

    @property
    def args(self):
        return [self.top + ".xum", "--lib", self.child.name]

    @property
    def files(self):
        return {self.top + ".xum": (HERE / (self.top + ".xum")).read_text(),
                self.child.name: self.child.read_text(),
                "example.v": (HERE / (self.top + "_tb.v")).read_text()}


def echoes():
    sent = []
    for index in range(260):
        reset = int(index in (0, 130))
        value = (index * 41 + 17) % 256
        row = dict(inputs=dict(rst=reset, code=value))
        if index:
            row["before"] = dict(echo=sent[-2] if len(sent) >= 2 else 0)
        if reset:
            sent.clear()
        else:
            sent.append(value)
        row["expect"] = dict(echo=sent[-2] if len(sent) >= 2 else 0)
        yield row


def cases():
    yield Case("capture", HERE.parent / "hdl_history/Trial.xum",
               dict(rst=1, flush=1, en=1, valid=1, data=13), dict(frame=14),
               list(samples(13, 2, False)), ("low_tag", "cleared", "held"), 42)
    yield Case("relay", HERE / "reverse_byte.xum", dict(rst=1, code=8),
               dict(echo=8), list(echoes()), ("round_trip",), 16)
