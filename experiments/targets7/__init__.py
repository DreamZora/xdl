"""Controlled edits to one parameterized source, on two external tool flows."""
from pathlib import Path
from dataclasses import dataclass
import json

from ..project_manifest.targets import resolve
from ..stage10 import PROJECT

HERE = Path(__file__).resolve().parent
SOURCE = (HERE/"PipeAdd.xum").read_text()
ASIC = resolve(PROJECT)
FAST, TYP, SLOW = ASIC.device.config["corners"]


@dataclass(frozen=True)
class Edit:
    name: str
    part: str = "hx1k"
    corner: str = TYP
    period: int = 10
    flip: int = 0

    def source(self):
        return SOURCE.replace("left +& right", "left +& (right ^ 1)") if self.flip else SOURCE

    def events(self):
        # One fill edge and one flush edge. No reset on this design.
        previous = None
        for index in range(257):
            lhs, rhs = divmod(index % 256, 16)
            for clk in (0, 1):
                if clk:
                    previous = ((index-1)//16 + (((index-1) % 16) ^ self.flip)) if index else None
                yield dict(inputs=dict(clk=clk, lhs=lhs, rhs=rhs), expect=dict(sum=previous))


CASES = (Edit("base"), Edit("low", "lp1k"), Edit("ultra", "up5k"),
         Edit("fast", corner=FAST), Edit("slow", corner=SLOW), Edit("tight", period=1),
         Edit("logic", flip=1), Edit("restore"))
EVENTS = {e.flip: list(e.events()) for e in (CASES[0], CASES[-2])}
VECTORS = {flip: "".join(json.dumps(row)+"\n" for row in rows) for flip, rows in EVENTS.items()}


def fpga(part):
    """Use 9a dependency closure, changing only the selected device."""
    import tomllib
    path = HERE/"xumi.toml"
    data = tomllib.loads(path.read_text())
    data["target"]["device"] = f"{part}.toml"
    return resolve(path, data)
