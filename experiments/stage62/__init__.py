"""Stage 62 incremental requests. No simulator, masks or target-specific flags."""
from itertools import permutations
from pathlib import Path

from ..stage52.fixtures import name
from ..stage62history import SOURCE as HISTORY
from ..stage62flow.__main__ import FLOW, FORMS, LIB
from ..stage62mul.__main__ import FORMS as MUL

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EDITS = {
    "product": ("next x = rst ? 0 : a", "next x = rst ? 0 : b"),
    "frames": ("cat(last, frame)", "cat(!last, frame)"),
    "filter": ("sample & agreed ?", "sample & !agreed ?"),
}
ORDER = tuple(permutations(FORMS))
STEPS = dict(deeper=(3, False), back=(2, False), same=(2, False), bad=(0, False),
             recover=(2, False), change=(2, True), restore=(2, False))


def inputs(task, form):
    if task == "product":
        return MUL[form]
    if task == "frames":
        return (FLOW/form/"FrameTags.xdl",) + (() if form == "explicit" else (LIB,))
    top = HISTORY / form / "Filter.xdl"
    return (top, top.with_name("Tap.xdl")) if form == "generated" else (top,)


def request(task, form, n, emit):
    top, *files = inputs(task, form)
    query = dict(version=1, top=name(top), params={"STAGES" if task == "product" else "N": n},
                 emit=["sv"] if emit else [])
    if task == "frames" and files:
        query["libraries"] = {"std.queues": "std/queues.xum"}
    elif files:
        query["libs"] = [name(p) for p in files]
    return query
