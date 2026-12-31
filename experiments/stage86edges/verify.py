"""Independent checks for both the current circuit and the last published build."""
from hashlib import sha256

from xumi_tools.coverage import require
from xumi_tools.project import encoded
from . import CELL, INPUTS, REQUEST, model
from .cases import ORDER

# Sample numbers start at one. Dict order selects the expected first reported pin.
DIFF = {"leaf": (2, "after", {"feed": [0, 1], "held": [1, 0]}),
        "image": (3, "before", {"word": [133, 117]})}
ERRORS = {
    "wrong_edge": ("E_CLOCK", "Top.first", ("Top.xdl", 4, 39), ("Layer.xdl", 3, 10)),
    "wrong_pin": ("E_PORT", "Top.last", ("Top.xdl", 5, 52), ("Layer.xdl", 2, 8)),
    "bad_image": ("E_IMAGE", "Top.lut", ("code.hex", 2, 1), ("Table.xdl", 3, 41)),
    "conflict": ("E_TIMING_CONFLICT", "Top.first.inner", ("leaf.xdlt", 1, 30), ("board.xdlt", 1, 18)),
    "rom_loop": ("E_COMB_LOOP", "Top", ("Top.xdl", 6, 14), ("Table.xdl", 1, 62)),
    "leaf": ("E_MISMATCH", "Top", ("Top.xdl", 7, 28), ("steps.jsonl", 2, 1)),
    "image": ("E_MISMATCH", "Top", ("Top.xdl", 9, 26), ("steps.jsonl", 3, 1)),
}
LOOP = ("E_COMB_LOOP", "Top", ("Top.xdl", 4, 14), ("Layer.xdl", 2, 67))


def first_difference(rows):
    for i, (want, got) in enumerate(zip(model(), rows, strict=True), 1):
        for phase in ("before", "after"):
            if want[phase] != got[phase]:
                pins = {k: [v, got[phase][k]] for k, v in want[phase].items() if got[phase][k] != v}
                return i, phase, pins
    raise ValueError("missing divergence")


def check_error(key, issue, trace):
    def at(loc):
        return loc["file"], loc["line"], loc["column"]

    code = issue["code"]
    require((code, issue["instance"], at(issue["primary"]), at(issue["secondary"])) ==
            (ERRORS[key] if key in ERRORS else LOOP), (key, issue))
    if code == "E_MISMATCH":
        index, phase, pins = DIFF[key]
        signal = next(iter(pins))
        old, new = pins[signal]
        event = dict(kind="sample", index=index, phase=phase, signal=signal, expected=old,
                     actual=new, inputs=INPUTS[index - 1])
        require(issue["event"] == event and trace == model()[:index-1], ("wrong first error", issue))
    else:
        require(trace is None and issue["event"] is None, ("unexpected execution", key))
    if code != "E_COMB_LOOP":
        return

    path = issue["message"].split(" -> ")[1:]
    if key == "rom_loop":
        pins = ["lut.q", "lut.q", "lut.data", "lut.addr", "lut.addr", "lut.q"]
    else:
        left, right = ("driver", "ret") if key == "moved_loop" else ("first", "last")
        pins = []
        for name in (left, right):
            pins.extend(name + "." + pin for pin in (
                "q", "q", "inner.q", "inner.q", "inner.selected", "inner.d", "inner.d", "d", "d"))
            pos = "6:25" if key == "shifted_loop" else "4:25"
            if key == "leaf_loop" and name == right:
                pos = "5:20"
            require(f"Top.{name}.inner.selected ({CELL}:{pos})" in path, ("wrong child span", path))
        pins.append(left + ".q")
    require([p.split(" ")[0] for p in path] == ["Top." + pin for pin in pins], ("wrong path", path))


def check_artifacts(step, out):
    require(out.keys() == set(REQUEST["emit"]), ("missing artifact", step.name))
    sources = {k: sha256(v.encode()).hexdigest() for k, v in step.files.items() if k.endswith(".xdl")}
    graph = out["source-graph"]
    require({f["path"]: f["sha256"] for f in graph["files"]} == sources and
            graph["bindings"] == [dict(key="local.cells", library="Cells", local="C",
                path="cells/index.xdl", source="Layer.xdl", line=1, column=8)], "wrong library")
    design = step.design
    clk = "sys" if design == "clock" else "clk"
    a, b = ("driver", "ret") if design == "moved" else ("first", "last")
    names = [a + ".inner", a, b + ".inner", b, "lut"]
    paths = dict(zip(("Top." + n for n in names), ORDER[:-1], strict=True))
    timing = out["timing"]
    clocks = timing["clock_bindings"]
    require(out["map"]["paths"] == {"Top": "Top", **paths} and len(clocks) == len(paths)
            and {v["instance"]: v["definition"] for v in clocks} == paths
            and all(v["root_port"] == clk and v["port"] == "c" for v in clocks)
            and [(v["port"], v["period_ns"]) for v in timing["clocks"]] ==
            [(clk, "16" if design == "period" else "10")], ("wrong binding", step.name))


def check_pair(step, hot, cold):
    require(hot["version"] == 1 and hot["ok"] is (step.rebuilt is not None),
            (step.name, hot.get("diagnostic")))
    if step.rebuilt is None:
        require(hot == cold and hot.keys() == {"version", "ok", "diagnostic"} |
                ({"trace"} if step.check == "base" else set()), ("stale failure", step.name))
        check_error(step.design, hot["diagnostic"], hot.get("trace"))
        return
    cache = dict(rebuilt=step.rebuilt, reused=[n for n in ORDER if n not in step.rebuilt],
                 timing_rebound=bool(step.rebuilt or step.rebind), plan_reused=not step.rebuilt)
    fresh = dict(rebuilt=ORDER, reused=[], timing_rebound=True, plan_reused=False)
    require(cold["top"] == "Top" and encoded(cold) == encoded(cold | fresh)
            and encoded(hot) == encoded(cold | cache), ("hot/cold difference", step.name))
    raw = step.check == "raw"
    end = dict(checked=0 if raw else len(INPUTS), samples=len(INPUTS), status="ok", engine="interpreter")
    require(encoded(hot["trace"]) == encoded([*model(step.design), end]), ("samples", step.name))
    if raw:
        require(first_difference(hot["trace"][:-1]) == DIFF[step.design], "changed first difference")
    check_artifacts(step, hot["artifacts"])
