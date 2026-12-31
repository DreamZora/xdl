"""Independent vectors and eligibility checks for the stage 94 V1 sessions."""
import json
from pathlib import Path

from ...stage7d import engine_errors as edges
from ...stage72 import require
from ...stage74 import encoded
from ...stage94 import spec
from ...stage94.xumi.native import design

HERE = Path(__file__).resolve().parents[2] / "stage94" / "xumi"
CASES = {
    "mac1": dict(W=9, S=4, L=2),
    "fifo2": dict(W=17, D=3, POLICY=2),
}
SHORT = ("source", "first", "reuse")
HITS = {"reuse": 2, "block": 256, "medium": 8192, "long": 16384}
STEPS = (*SHORT, "block", "medium", "long", "fault", "repair")


def stream(name):
    block = list(spec.cases(name))
    require(len(block) == 256 and block[0][0]["rst"] == 1, "changed stage 94 trace")
    last = block[-1][2]
    if name == "fifo2":
        # Not full, so ready does not depend on the new reset row's ro.
        require(last == dict(vo=0, ri=1, dout=0), "reset boundary is not empty")
    for i in range(HITS["long"]):
        pins, before, after = block[i % len(block)]
        if i and i % len(block) == 0:
            before = last
        row = dict(inputs=pins, expect=after)
        if i:
            row["before"] = before
        yield row, encoded(dict(sample=i+1, before=before, after=after)).rstrip()


def error(name, row, src):
    value = row["before"]["dout"]
    bad = encoded(row | {"before": row["before"] | {"dout": value ^ 1}})
    inputs = row["inputs"]
    phase = dict(kind="sample", index=1025, inputs=inputs, phase="before", signal="dout",
                 actual=value, expected=value ^ 1)
    token = (22, 22, "slice") if name == "mac1" else (31, 28, "?")
    line, column, text = token
    require(src.read_text().splitlines()[line-1][column-1:].startswith(text), "drive span")
    msg = (f"sample 1025 phase=before signal=dout expected={value ^ 1} actual={value} "
           f"inputs={encoded(inputs).decode().rstrip()} in Trial {json.dumps(CASES[name], sort_keys=True)}")
    diag = dict(code="E_MISMATCH", event=phase, instance="Trial", params=CASES[name],
                message=msg, primary=edges.span(src.name, *token),
                secondary=edges.span("fault", 1025, 1, bad[:-1]))
    return bad, diag


def prepare(root, name):
    stem, params = design(name)
    require(params == CASES[name], "stage 94 parameter drift")
    src = HERE / f"{stem}.xum"
    (root / src.name).write_bytes(src.read_bytes())
    vectors = bytearray()
    views = []
    for i, (row, view) in enumerate(stream(name), 1):
        if i == 1025:
            bad, diag = error(name, row, src)
            (root / "fault").write_bytes(vectors + bad + b"{broken\n")
        vectors.extend(encoded(row))
        views.append(view)
        if i in HITS.values():
            (root / str(i)).write_bytes(vectors)

    def sequence(engine):
        req = dict(version=1, top=src.name, params=CASES[name])
        fields = dict(artifacts={}, ok=True, version=1, top="Trial", plan_reused=False,
                      timing_rebound=True, rebuilt=["Trial"], reused=[])
        yield encoded(req), encoded(fields)
        req["engine"] = engine
        fields.update(rebuilt=[], reused=["Trial"], timing_rebound=False)
        for step in STEPS[1:]:
            if step == "fault":
                head = encoded(dict(version=1, ok=False, diagnostic=diag))[:-2]
                yield encoded(req | dict(sim="fault")), head + b',"trace":[' + b",".join(views[:1024]) + b"]}\n"
                continue
            n = HITS.get(step, 2)
            end = encoded(dict(checked=n, samples=n, status="ok", engine=engine)).rstrip()
            head = encoded(fields | {"plan_reused": step != "first"})[:-2]
            expected = head + b',"trace":[' + b",".join(views[:n]) + b"," + end + b"]}\n"
            yield encoded(req | dict(sim=str(n))), expected

    return {engine: list(sequence(engine)) for engine in ("interpreter", "orc")}


def cdc():
    """Drive zero first, then the requested level. Simultaneous edges stay simultaneous."""
    rows = []
    for pins, before, after in spec.cases("cdc"):
        rows.append(dict(inputs=pins | dict(clk_src=0, clk_dst=0), expect=before))
        rows.append(dict(inputs=pins, expect=after))
    require(len(rows) == 3072, "changed CDC clocks")
    return ("cdc94", {"cdc.xum": (HERE / "cdc.xum").read_text()}, rows, "events",
            "events", edges.EVENTS, edges.span("cdc.xum", 1, 8, "Trial"), "Trial", {}, {})


def memory():
    """Exercise the same queue contract with RAM storage instead of shift slots."""
    depth = CASES["fifo2"]["D"]
    params = dict(D=depth, W=CASES["fifo2"]["W"])
    used = 0
    rows = []
    replacements = 0

    def visible(pins):
        return dict(used=used, data_out=pins["dout"], valid_out=pins["vo"], ready_in=pins["ri"])

    for pins, before, after in spec.cases("fifo2"):
        row = dict(inputs=dict(rst=pins["rst"], valid_in=pins["vi"],
                               data_in=pins["di"], ready_out=pins["ro"]))
        if before is not None:
            row["before"] = visible(before)
        if pins["rst"]:
            used = 0
        else:
            enqueue = pins["vi"] & before["ri"]
            dequeue = pins["ro"] & before["vo"]
            replacements += int(used == depth and enqueue and dequeue)
            used += enqueue - dequeue
        require(0 <= used <= depth, "RAM queue count")
        rows.append(row | dict(expect=visible(after)))
    require(used == 0 and replacements, "missing full replacement or drain")
    return ("memory", {"fifo.xum": Path("examples/storage/fifo.xum").read_text()}, rows,
            "sim", "sim", "LLVM ORC does not support memory cells. Use the interpreter",
            edges.span("fifo.xum", 11, 13, "cells"), "Fifo", params, params)


def controls(plain, jit):
    """Both CLI and V1, each repeated once to test recovery on an existing plan."""
    results = {}
    for case in (*edges.limitations(), cdc(), memory()):
        key, files, rows, mode, retry, reason, source, instance, params, resolved = case
        trace = edges.observations(rows, retry)
        diagnostic = dict(code="E_TARGET", instance=instance, params=resolved, primary=source,
                          secondary=None, event=None)
        with edges.session(plain if key == "disabled" else jit, files, params) as run:
            for hit in (False, True):
                edges.check_failure(*run.invoke("orc", mode, edges.lines(rows)), diagnostic, b"", reason)
                engine = run.success("interpreter", retry, rows, trace, hit)
        results[key] = dict(mode=mode, reason=reason, source=source, retry=retry,
                            actual=engine, samples=len(rows))
    return results
