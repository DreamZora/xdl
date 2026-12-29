"""An independent state recurrence for two same-named designs and one bound library."""
from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path

from ..stage74 import encoded
from ..stage87decode import sha

HERE = Path(__file__).resolve().parent
TOP = (HERE / "Bucket.xdl").read_bytes()
LEAF = (HERE / "Fold.xdl").read_bytes()
INDEX = b'library Calc { export Fold from "Fold.xdl" }\n'
ROUNDS = 101
SIZE = 31


@dataclass(frozen=True)
class Step:
    name: str
    branch: str
    root: str = "left"
    args: str = "default"
    change: str = ""
    fault: str = ""
    subtract: bool = False
    source_only: bool = False
    first_plan: bool = False
    offset: int = 0


START = (
    Step("cold_error", "cold", fault="source"),
    Step("cold_source", "cold", change="all", source_only=True),
    Step("no_plan", "hit", first_plan=True),
)
STEPS = (
    Step("same", "hit", offset=1),
    Step("bad_leaf", "miss", fault="source"),
    Step("restore_leaf", "hit"),
    Step("partial", "miss", args="partial", change="top"),
    Step("partial_again", "ineligible", args="partial"),
    Step("explicit", "ineligible", args="full"),
    Step("explicit_again", "hit", args="full", offset=2),
    Step("first_difference", "hit", args="full", fault="before"),
    Step("corrected", "hit", args="full"),
    Step("subtract", "miss", args="full", change="all", subtract=True),
    Step("undo", "miss", args="full", change="all"),
    Step("other", "miss", root="right", change="all", subtract=True),
    Step("other_again", "hit", root="right", subtract=True),
    Step("bind", "ineligible", root="lib", change="all"),
    Step("bind_again", "ineligible", root="lib"),
    Step("swap", "ineligible", root="lib", change="all", subtract=True),
    Step("swap_again", "ineligible", root="lib", subtract=True),
    Step("swap_back", "ineligible", root="lib", change="all"),
    Step("return_source", "ineligible", change="all", source_only=True),
    Step("return_sim", "hit", first_plan=True),
    Step("bad_vector", "hit", fault="vector"),
    Step("repaired", "hit"),
)


def schedule():
    for step in START:
        yield 0, step
    for i in range(1, ROUNDS+1):
        for step in STEPS:
            yield i, step


def manifest(i, step):
    top = step.root + "/Bucket.xdl"
    req = dict(version=1, top=top)
    leaf = LEAF.replace(b"+%", b"-%") if step.subtract else LEAF
    if step.fault == "source":
        leaf = leaf.replace(b"prior +%", b"ghost +%")
    if step.root == "lib":
        key = f"local.calc{i}"
        lib = "minus" if step.subtract else "plus"
        req["libraries"] = {key: lib + "/index.xdl"}
        source = f"import {key} as M\n".encode() + TOP.replace(b"= Fold(", b"= M.Fold(")
        files = {top: source, lib+"/Fold.xdl": leaf, lib+"/index.xdl": INDEX}
        child = key.replace(".", "$") + "$$Fold"
    else:
        path = step.root + "/Fold.xdl"
        req["libs"] = [path]
        files = {top: TOP, path: leaf}
        child = "Fold"
    if step.args != "default":
        req["params"] = {"START": 10+i}
        if step.args == "full":
            req["params"]["STRIDE"] = 3
    if not step.source_only:
        req["sim"] = "steps"
    return req, files, [child, "Bucket"]


def vectors(seed, start, subtract):
    value = start
    for i in range(1, SIZE+1):
        inputs = dict(rst=int(i in (1, 17)), enable=int(i % 5 != 0),
                      value=(seed * 71 + i * 53) % 256)
        delta = (inputs["value"] + 3) * (-1 if subtract else 1)
        prior = dict(total=value, preview=(value+delta) % 256)
        if inputs["rst"]:
            value = start
        elif inputs["enable"]:
            value = prior["preview"]
        row = dict(inputs=inputs, expect=dict(total=value, preview=(value+delta) % 256))
        if i > 1:
            row["before"] = prior
        yield row


def source_error():
    msg = ("unknown or unreadable value ghost in Fold {} in instance Bucket.stepper "
           "called from left/Bucket.xdl:7:14")
    error = dict(code="E_NAME", event=None, instance="Bucket.stepper", message=msg, params={},
                 primary=dict(file="left/Fold.xdl", line=2, column=15, end_column=20),
                 secondary=dict(file="left/Bucket.xdl", line=7, column=14, end_column=21))
    return encoded(dict(version=1, ok=False, diagnostic=error))


def break_row(row, i, start, fault):
    params = dict(START=start, STRIDE=3)
    event = dict(index=i, kind="sample")
    if fault == "before":
        # Simultaneous mismatches in both phases. Prefer declaration order to JSON order.
        actual = row["before"]["total"]
        for phase in ("before", "expect"):
            for signal in ("total", "preview"):
                row[phase][signal] ^= 1
        event.update(phase="before", inputs=row["inputs"], signal="total",
                     expected=actual ^ 1, actual=actual)
        place, code = (9, 23, 26), "E_MISMATCH"
        msg = (f"sample {i} phase=before signal=total expected={actual ^ 1} actual={actual} "
               f"inputs={encoded(row['inputs']).decode().strip()} in Bucket {json.dumps(params)}")
    else:
        row["inputs"]["value"] = -1
        place, code = (1, 8, 14), "E_VECTOR"
        column = encoded(row).index(b"-1")+3  # the last port consumes the closing brace
        msg = f"sample {i}: expected unsigned integer for value, got -1 at line 1 column {column}"
    line = encoded(row)
    primary = dict(file="left/Bucket.xdl", line=place[0], column=place[1], end_column=place[2])
    secondary = dict(file="steps", line=i, column=1, end_column=len(line))
    return line, dict(code=code, event=event, instance="Bucket", message=msg,
                      params=params, primary=primary, secondary=secondary)


@lru_cache(maxsize=24)
def stimulus(seed, start, subtract, fault):
    lines, observations, error = [], [], None
    for i, row in enumerate(vectors(seed, start, subtract), 1):
        if (fault == "before" and i == 19) or (fault == "vector" and i == 9):
            line, error = break_row(row, i, start, fault)
            lines.extend((line, b"{broken\n"))
            break
        lines.append(encoded(row))
        observations.append(dict(sample=i, before=row.get("before"), after=row["expect"]))
    if not error:
        observations.append(dict(status="ok", engine="interpreter", samples=SIZE, checked=SIZE))
    return b"".join(lines), b',"trace":' + encoded(observations).rstrip() + b"}\n", error


def packet(i, step):
    req, files, defs = manifest(i, step)
    start = req.get("params", {}).get("START", 7)
    suffix = b"}\n"
    error = None
    if not step.source_only:
        seed = i*3 + step.offset
        files["steps"], suffix, error = stimulus(seed, start, step.subtract, step.fault)

    def reply(fresh):
        if step.fault == "source":
            return source_error()
        if error:
            return encoded(dict(version=1, ok=False, diagnostic=error))[:-2] + suffix
        rebuilt = defs if fresh or step.change == "all" else (["Bucket"] if step.change else [])
        hit = not (rebuilt or step.first_plan or step.source_only)
        header = dict(version=1, top="Bucket", ok=True, artifacts={}, rebuilt=rebuilt,
                      reused=[d for d in defs if d not in rebuilt],
                      plan_reused=hit, timing_rebound=bool(rebuilt))
        return encoded(header)[:-2] + suffix

    return encoded(req), files, reply(False), reply(True)


def hashes(req, files, hot, cold):
    return [sha(req), sha(encoded({k: sha(v) for k, v in files.items()})), sha(hot), sha(cold)]
