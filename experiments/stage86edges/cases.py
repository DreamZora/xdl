"""Explicit edits, observations, and independent invalidation expectations."""
from dataclasses import dataclass

from . import CELL, FILES, GATE, REQUEST, TOP, snapshot

ORDER = ["local$cells$$Gate$K$1", "Layer$K$1", "local$cells$$Gate$K$2", "Layer$K$2", "Table", "Top"]
ROOT = ["Top"]
LEAF = ORDER[:4] + ROOT
ROM = ["Table", "Top"]
LOOP = TOP.replace("K = 2", "K = 1")
MOVED = TOP.replace("first", "driver").replace("last", "ret")
SHIFT = {CELL: "\n\n" + GATE}
CHANGES = {
    "straight": {"Top.xdl": TOP.replace("x ^ last.q", "x")},
    "loop": {"Top.xdl": LOOP},
    "leaf_loop": {CELL: GATE.replace("selected = saved", "selected = d")},
    "rom_loop": {"Top.xdl": TOP.replace("addr = addr", "addr = slice(lut.q, 0, 0)")},
    "wrong_edge": {"Top.xdl": TOP.replace("rising", "falling")},
    "wrong_pin": {"Top.xdl": TOP.replace("d = first", "z = first")},
    "bad_image": {"code.hex": "14\n100\n"},
    "conflict": {"leaf.xdlt": "timing for Top.first.inner { clock c = 12ns }\n"},
    "moved": {"Top.xdl": MOVED},
    "moved_loop": {"Top.xdl": MOVED.replace("K = 2", "K = 1")},
    "shifted": SHIFT,
    "shifted_loop": SHIFT | {"Top.xdl": LOOP},
    "port": {"Top.xdl": TOP.replace("out word:", "out echo: bit, out word:")
             .replace("drive word", "drive echo = first.q\n        drive word")},
    "clock": {p: FILES[p].replace("clk", "sys") for p in ("Top.xdl", "board.xdlt")},
    "period": {"board.xdlt": "timing for Top { clock clk = 16ns }\n"},
    "leaf": {CELL: GATE.replace("next saved = d", "next saved = !d")},
    "image": {"code.hex": "14\n75\n"},
    "base": {},
}


@dataclass
class Step:
    name: str
    design: str = "base"
    rebuilt: list[str] | None = None  # None means a diagnostic, including simulation failures.
    check: str = "model"
    rebind: bool = False

    @property
    def request(self):
        if self.design == "conflict":
            return dict(REQUEST, timing=["board.xdlt", "leaf.xdlt"])
        return REQUEST

    @property
    def files(self):
        mode = self.design if self.check == "model" else self.check
        return snapshot(CHANGES[self.design], mode)


def schedule():
    # First encounter with forward references happens in a failed build.
    yield Step("straight", "straight", ORDER)
    yield Step("first_loop", "loop")
    yield Step("straight_back", "straight", [])
    yield Step("baseline", rebuilt=ROOT)
    yield Step("repeat", rebuilt=[])
    for key in ("loop", "leaf_loop", "rom_loop", "wrong_edge", "wrong_pin", "bad_image", "conflict"):
        yield Step(key, key)
        yield Step(key + "_back", rebuilt=[])
    for key, affected in (("moved", ROOT), ("shifted", LEAF), ("port", ROOT),
                          ("clock", ROOT), ("period", [])):
        yield Step(key, key, affected, rebind=True)
        if key in ("moved", "shifted"):
            yield Step(key + "_loop", key + "_loop")
            yield Step(key + "_repair", key, [])
        yield Step(key + "_back", rebuilt=affected, rebind=True)
    for key, affected in (("leaf", LEAF), ("image", ROM)):
        # Restore before forcing E_MISMATCH. The failing request itself must have
        # built the changed hardware when the next stimulus-only repair reuses it.
        yield Step(key + "_raw", key, affected, "raw")
        yield Step(key + "_raw_back", rebuilt=affected)
        yield Step(key + "_mismatch", key, check="base")
        yield Step(key + "_fixed", key, [])
        yield Step(key + "_back", rebuilt=affected)
