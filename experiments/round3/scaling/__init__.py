"""Held-out task 3. Frozen candidates live in experiments.round2."""
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
STRIP = (HERE / "Strip.xdl").read_text()
LOG = (HERE / "ScaleLog.xdl").read_text()


def ports(width, log):
    inputs = dict(clk=1, rst=1, advance_in=1, sample=8)
    if log:
        return SimpleNamespace(name="ScaleLog", inputs=inputs | dict(mask=8, peek=4),
                               outputs=dict(pending=1, location=4, data=8, history=8))
    return SimpleNamespace(name="Strip", inputs=inputs,
                           outputs=dict(sent=1, last=1, position=4, cursor=width, slot=width,
                                        numerator=11, nearest=9, code=8))
