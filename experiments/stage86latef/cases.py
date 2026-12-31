"""The top's final child arrives after the last nested cycle check."""
from dataclasses import dataclass

from xumi_tools.coverage import require
from ..stage86edges import GATE, REQUEST
from ..stage86edits import sha, wire

NEST = """module Nest(in c: clock, in r: reset, in d: bit, out q: bit) {
    sync rising(c) reset high(r) {
        inst head = Gate[K = 1](c = c, r = r, d = d ^ tail.q)
        inst tail = Gate[K = 2](c = c, r = r, d = head.q)
        drive q = head.q
    }
}
"""
TOP = """module Top[K: pos = 3](in c: clock, in r: reset, in d: bit, out q: bit, out tap: bit) {
    sync rising(c) reset high(r) {
        inst nested = Nest(c = c, r = r, d = d ^ late.q)
        inst late = Gate[K = K](c = c, r = r, d = !nested.q)
        drive q = nested.q
        drive tap = late.q
    }
}
"""
INPUTS = [dict(r=r, d=d) for r, d in [(1, 0), (0, 1), (0, 0), (0, 0), (0, 1), (1, 1), (0, 1)]]


@dataclass(frozen=True)
class Edit:
    name: str
    inverted: bool = False
    straight: bool = False
    param: int | None = None
    key: str = ""
    promote: bool = False
    fault: str = ""

    @property
    def request(self):
        req = dict(version=1, top="Nest.xdl" if self.promote else "Top.xdl",
                   libs=[] if self.promote else ["Nest.xdl"], emit=REQUEST["emit"], sim="checks.jsonl")
        if self.key:
            req["libraries"] = {self.key: "cells/index.xdl"}
        else:
            req["libs"].append("Gate.xdl")
        if self.param is not None:
            req["params"] = {"K": self.param}
        return req

    @property
    def files(self):
        nest = NEST.replace("d = d ^", "d = !d ^") if self.inverted else NEST
        top = TOP.replace("d ^ late.q", "d") if self.straight else TOP
        if self.fault == "inner":
            nest = nest.replace("K = 2", "K = 1")
        if self.fault == "pin":
            top = top.replace("d = !nested", "other = !nested")
        files = {"Nest.xdl": nest}
        if not self.promote:
            files["Top.xdl"] = top
        if self.key:
            files = {path: f"import {self.key} as C\n" + text.replace("= Gate[", "= C.Gate[")
                     for path, text in files.items()}
            files["cells/index.xdl"] = 'library Cells { export Gate from "Gate.xdl" }\n'
            files["cells/Gate.xdl"] = GATE
        else:
            files["Gate.xdl"] = GATE
        files["checks.jsonl"] = "".join(wire({"inputs": inputs}).decode() for inputs in INPUTS)
        return files

    def trace(self):
        # The two registers take opposite inputs. They may share a definition
        # when K=2, but they must never share simulation state.
        def pins():
            value = d ^ self.inverted ^ tail
            if self.promote:
                return dict(q=value)
            return dict(q=value if self.straight else value ^ late, tap=late)

        tail, late = 0, 0
        rows = []
        for i, sample in enumerate(INPUTS, 1):
            d = sample["d"]
            before = pins() if i > 1 else None
            if sample["r"]:
                tail, late = 0, 0
            else:
                tail, late = before["q"], 1 ^ before["q"]
            rows.append(dict(sample=i, before=before, after=pins()))
        return [*rows, dict(status="ok", checked=0, engine="interpreter", samples=len(rows))]


def edits():
    yield Edit("plain")
    yield Edit("replay")
    yield Edit("nested_only", inverted=True, straight=True)
    yield Edit("nested_replay", inverted=True, straight=True)
    yield Edit("explicit", inverted=True, straight=True, param=3)
    yield Edit("failed_restore", inverted=True, param=1, fault="outer")
    yield Edit("restore", inverted=True)
    yield Edit("undo")
    yield Edit("bad_loop", fault="inner")
    yield Edit("bad_pin", inverted=True, fault="pin")
    yield Edit("edit_again", inverted=True)
    yield Edit("edit_back")
    yield Edit("lift", promote=True)
    yield Edit("return")
    yield Edit("shared", param=2)
    yield Edit("separate", param=3)
    yield Edit("default")
    yield Edit("left", key="local.left")
    yield Edit("right", key="local.right")
    yield Edit("right_inner", key="local.right", inverted=True, straight=True)
    yield Edit("right_outer", key="local.right", inverted=True)
    yield Edit("right_loop", key="local.right", inverted=True, param=1, fault="outer")
    yield Edit("right_again", key="local.right")
    yield Edit("left_again", key="local.left")
    yield Edit("plain_again")


def gate_names(step):
    prefix = (step.key.replace(".", "$") + "$$") if step.key else ""
    return [f"{prefix}Gate$K${k}" for k in (1, 2, 3)]


def markers(step):
    """Original and retained constructors, interleaved with actual cycle checks."""
    one, two, three = ["+" + key for key in gate_names(step)]
    inner, outer = "?Top.nested", "?Top"
    cold = [two, one, inner, three, "+Nest", outer]
    if step.name in ("plain", "left", "right", "left_again", "plain_again"):
        return cold, cold
    if step.name in ("replay", "nested_replay", "explicit", "lift", "default"):
        return [], []
    if step.fault == "inner":
        return [one, inner], [inner]
    if step.straight or step.fault == "pin":
        return [two, one, inner], [inner]
    if step.fault == "outer":
        return [one, two, "+Nest", outer], (["+Nest", outer] if step.name == "failed_restore" else [outer])
    if step.name == "shared":
        return [two, one, "+Nest", outer], [outer]
    if step.name in ("restore", "return", "separate", "right_outer"):
        late = three if step.name in ("return", "separate") else "+Nest"
        return [three, two, one, "+Nest", outer], [late, outer]
    require(step.name in ("undo", "edit_again", "edit_back", "right_again"), step.name)
    return cold, [inner, "+Nest", outer]


def check_error(step, hot, cold):
    require(hot == cold and hot.keys() == {"version", "ok", "diagnostic"} and hot["ok"] is False,
            ("stale error", step.name))
    issue = hot["diagnostic"]
    code, path, params, primary, secondary = {
        "inner": ("E_COMB_LOOP", "Top.nested", {}, ("Nest.xdl", 3, 14), ("Gate.xdl", 1, 66)),
        "outer": ("E_COMB_LOOP", "Top", {"K": 1}, ("Top.xdl", 3 + bool(step.key), 14),
                  ("Nest.xdl", 1 + bool(step.key), 54)),
        "pin": ("E_PORT", "Top.late", {"K": 3}, ("Top.xdl", 4, 47), ("Gate.xdl", 1, 8)),
    }[step.fault]
    locations = [tuple(issue[which][k] for k in ("file", "line", "column"))
                 for which in ("primary", "secondary")]
    require((issue["code"], issue["instance"], issue["params"], *locations) ==
            (code, path, params, primary, secondary), ("wrong error location", step.name))
    if code == "E_COMB_LOOP":
        child = "nested.head" if step.fault == "outer" else "head"
        layers = (child, "late" if step.fault == "outer" else "tail")
        route = []
        for name in layers:
            if name == "nested.head":
                route.extend(["nested.q"] * 2)
            route.extend(name + "." + pin for pin in ("q", "q", "selected", "d", "d"))
            if name == "nested.head":
                route.extend(["nested.d"] * 2)
        route.append(route[0])
        pins = issue["message"].split(" -> ")[1:]
        require([p.split()[0] for p in pins] == [path + "." + pin for pin in route], "wrong cycle")
        gate = "cells/Gate.xdl" if step.key else "Gate.xdl"
        for name in layers:
            require(f"{path}.{name}.selected ({gate}:4:25)" in pins, "wrong Gate source")


def verify_pair(step, row, hot, cold):
    prior, retained = markers(step)
    require(row["rc2"] == prior and row["bounded"] == row["first"] == retained,
            ("wrong transfers", step.name, row))
    if step.fault:
        check_error(step, hot, cold)
        return
    one, two, three = gate_names(step)
    names = [one, two, "Nest"]
    paths = {"Nest": "Nest", "Nest.head": one, "Nest.tail": two}
    if not step.promote:
        if step.param != 2:
            names.append(three)
        names.append("Top")
        paths = {"Top": "Top", "Top.nested": "Nest", "Top.nested.head": one,
                 "Top.nested.tail": two, "Top.late": two if step.param == 2 else three}
    require(cold["ok"] is True and cold["rebuilt"] == names and not cold["reused"]
            and cold["timing_rebound"] and not cold["plan_reused"], ("wrong cold definitions", step.name))
    if step.name in ("replay", "nested_replay", "explicit", "lift", "default"):
        rebuilt = []
    elif step.name in ("return", "separate"):
        rebuilt = [three, "Top"]
    elif step.name in ("shared", "restore", "right_outer"):
        rebuilt = ["Top"]
    elif step.name in ("plain", "left", "right", "left_again", "plain_again"):
        rebuilt = names
    else:
        rebuilt = ["Nest", "Top"]
    plan = not rebuilt and not step.promote
    flags = dict(rebuilt=rebuilt, reused=[s for s in names if s not in rebuilt],
                 plan_reused=plan, timing_rebound=not plan)
    require(hot == cold | flags and hot["trace"] == step.trace(), ("wrong trace or reuse", step.name))
    out = hot["artifacts"]
    require(out.keys() == set(REQUEST["emit"]) and out["map"]["paths"] == paths,
            ("wrong specialization", step.name))
    bindings = [dict(column=8, key=step.key, library="Cells", line=1, local="C", path="cells/index.xdl",
                     source=source) for source in ("Nest.xdl", "Top.xdl")] if step.key else []
    graph = out["source-graph"]
    sources = {path: sha(text.encode()) for path, text in step.files.items() if path.endswith(".xdl")}
    require(graph["bindings"] == bindings and {f["path"]: f["sha256"] for f in graph["files"]} == sources,
            ("wrong logical key or source", step.name))
