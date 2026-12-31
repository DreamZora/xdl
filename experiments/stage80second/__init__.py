"""Factor the prior group substitutions without changing unrelated project logic."""
from pathlib import Path

from ..baselines import cordic
from ..legacy_release import ROOT as V1
from ..rv32.parts.oracle import lane_vectors
from ..stage5.runner import edit
from ..stage13.cases import Case
from ..stage46b.runner import EXPLICIT, FAULTS as PRIOR, HERE as GROUP_PATH, SHIFT
from ..stage78lang import require
from ..syntax.verify_rtl import ROOT

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[0])
GROUP = original(ROOT / GROUP_PATH)
CORDIC_SHIFT = V1 / SHIFT.with_suffix(".xdl")
ARMS = ("explicit", "std-mux", "std-decode", "std-both", "dual-mux", "dual-decode", "dual-both")
FAULTS = {
    "Lane32": {
        "bytes": ("words = word, index = offset)", "words = word, index = offset ^ 1)",
                  (2, "after", "load", 1, 0)),
        "halves": ("index = slice(offset, 1, 1))", "index = slice(offset, 1, 1) ^ 1)",
                   (22, "after", "load", 1, 0)),
        "lane": PRIOR["Lane32"][1:],
    },
    "Cordic": {
        "column": ("words = a0, index = col)", "words = a0, index = col ^ 1)",
                   (3, "after", "dbg_z", 14680064, 15539195)),
        "row": ("index = slice(index, 3, 2))", "index = slice(index, 3, 2) ^ 1)",
                (3, "after", "dbg_z", 14680064, 16610547)),
        "axis": PRIOR["Cordic"][1:],
    },
}


def cases():
    rows, info = cordic.suite()
    info["pending_busy_edges"] = sum(not p["rst"] and p["valid_in"] and not old["ready_in"]
                                     for p, _, old in rows)
    info["aborted_steps"] = [old["dbg_step"] for p, _, old in rows[1:] if p["rst"] and not old["ready_in"]]
    yield Case("Cordic", {}, dict(clk=1, **cordic.INPUTS), cordic.OUTPUTS, rows, 74), info
    rows = list(lane_vectors())
    yield Case("Lane32", {}, dict(offset=2, size=2, unsigned_load=1, word=32, store_data=32),
               dict(aligned=1, load=32, byte_en=4, wdata=32), rows), dict(
                   aligned=sum(q["aligned"] for _, q in rows),
                   masks=sorted({q["byte_en"] for _, q in rows}))


def source(top, arm):
    require(arm in ARMS, arm)
    original = (V1 / EXPLICIT[top].with_suffix(".xdl")).read_text()
    if arm == "explicit":
        return original
    paired = (GROUP/(top+".xdl")).read_text()
    text = paired

    def restore(start, stop, first, end=None):
        # Keep the other substitution from 46b in place.
        old = paired[paired.index(start):paired.index(stop)]
        new = original[original.index(first):original.index(end or stop)]
        return edit(text, old, new)

    if arm.endswith("-decode"):
        if top == "Cordic":
            text = restore("// Q0.24", "// Take both shifts", "// Round atan")
        else:
            text = restore("inst halves", "inst lane", "let half", "let zeros")
            text = edit(text, "    let half = halves.data_out\n    let octet = bytes.data_out\n", "")
    if arm.endswith("-mux"):
        if top == "Cordic":
            text = restore("inst axis", "let init_z", "let init_x")
        else:
            text = edit(text, "    inst lane = C.XOneHotDecode[N = 4](index = offset)\n", "")
            text = restore("drive byte_en", "drive wdata", "drive byte_en")
    return edit(text, "import std.coding", "import checked.select") if arm.startswith("dual-") else text


def faults(top, arm):
    if arm.startswith("dual-"):
        for key, fault in FAULTS[top].items():
            which = "decode" if key in ("lane", "axis") else "mux"
            if arm.endswith((which, "both")):
                yield key, fault


def hierarchy(top, arm):
    """Expected elaborated definitions including private children and shared specializations."""
    graph = {top: {}}
    if top == "Cordic":
        graph[top].update(cordic.GRAPH[top])
        graph["CordicShift"] = {}

    def use(name, n, w=None):
        spec = f"XMux$N${n}$W${w}" if w else f"XOneHotDecode$N${n}"
        pick = "std$coding$$"+spec
        if w:
            graph[pick] = {}
        else:
            pad = "std$coding$$XPad64$W$2"
            graph[pick] = dict(addr=pad)
            graph[pad] = {}
        if arm.startswith("dual-"):
            check = f"checked$select$$IndexValid$N${n}"
            graph[check] = {}
            wrapper = "checked$select$$"+spec
            graph[wrapper] = dict(check=check, pick=pick)
            pick = wrapper
        graph[top][name] = pick

    if arm.endswith(("mux", "both")):
        if top == "Lane32":
            use("halves", 2, 16)
            use("bytes", 4, 8)
        else:
            for name in ("row0", "row1", "row2", "row3", "atan"):
                use(name, 4, 24)
    if arm.endswith(("decode", "both")):
        use("lane" if top == "Lane32" else "axis", 4)
    return graph
