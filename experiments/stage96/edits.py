"""Negative elaboration, endpoint intent and mutation/recovery of parameterized circuits."""

from pathlib import Path
from tempfile import TemporaryDirectory

from xumi_tools.wiring.check import verify
from ..stage6a.oracle import vectors_text
from . import HERE, cases, pipeline
from .runner import EMIT, MANUAL, equal, files, session

TRANSFER = "src.valid = v[i], dst.ready = back[i]"


def endpoints(n, w):
    instances, checks = {}, {}
    for i in range(n):
        path = f"pipeline.u[{i}]"
        instances[path] = f"slot$W${w}"
        for pin in ("clk", "rst", "flush"):
            checks[f"{path}.{pin}"] = ["input", 1, pin]
        checks[f"{path}.stop"] = ["input", 1, ["bit_at", i, "stop"]]
        for field, width, sig in (("data", w, "d"), ("valid", 1, "v")):
            prev = "src" if not i else f"u[{i-1}].dst"
            checks[f"{path}.src.{field}"] = ["input", width, f"{sig}[{i}]"]
            checks[f"pipeline.{sig}[{i}]"] = ["bind", width, f"{prev}.{field}"]
            checks[f"{path}.dst.{field}"] = ["output", width]
        checks[f"{path}.src.ready"] = ["output", 1]
        checks[f"{path}.dst.ready"] = ["input", 1, f"back[{i}]"]
        nxt = "dst" if i == n-1 else f"u[{i+1}].src"
        checks[f"pipeline.back[{i}]"] = ["bind", 1, f"{nxt}.ready"]
    checks["pipeline.src.ready"] = ["drive", 1, "u[0].src.ready"]
    checks["pipeline.dst.valid"] = ["drive", 1, f"u[{n-1}].dst.valid"]
    checks["pipeline.dst.data"] = ["drive", w, f"u[{n-1}].dst.data"]
    return dict(top="pipeline", instances=instances, complete=list(instances), checks=checks)


def wiring(work, compiler, case, originals, request):
    contract = endpoints(case.params["N"], case.params["W"])
    file = request["top"]
    text = originals[file]
    swaps = {
        "as_written": (TRANSFER, TRANSFER, None),
        "named_order": (TRANSFER, "dst.ready = back[i], src.valid = v[i]", None),
        "swapped": (TRANSFER, "src.valid = back[i], dst.ready = v[i]", "pipeline.u[0].src.valid"),
        "neighbor": ("stop, i)", "stop, N - i - 1)", "pipeline.u[0].stop"),
    }
    results = {}
    for key, (old, new, target) in swaps.items():
        equal(text.count(old), 1, key)
        overlay = {str(work/file): text.replace(old, new)}
        req = dict(request, emit=["ir", "map"])
        changed = dict(req, overlays=overlay)
        check, behavior, restored = session(work, compiler, [
            changed, dict(changed, sim="vectors.jsonl"), dict(req, sim="vectors.jsonl")])
        equal((check["ok"], restored["ok"]), (True, True), key)
        artifacts = check["artifacts"]
        try:
            report = verify(contract, {}, artifacts["ir"], artifacts["map"])
        except ValueError as exc:
            if not target or target not in str(exc) or "expression at " not in str(exc):
                raise
            event = behavior["diagnostic"]["event"]
            equal(behavior["diagnostic"]["code"], "E_MISMATCH", key)
            results[key] = dict(rejected=str(exc), event=event)
        else:
            if target:
                raise ValueError(f"undetected {target}")
            equal(behavior["trace"], restored["trace"], key)
            results[key] = dict(endpoints=len(report["checked"]))
        artifacts = restored["artifacts"]
        verify(contract, {}, artifacts["ir"], artifacts["map"])
    return results


# Each replacement changes the elaborated graph or its observable behavior.
def mutations(name):
    if name == "sum_tree":
        yield "excess", "for i in N", "for k in 65537 {} for i in N", "E_LIMIT"
        yield "overlap", "node[N + i]", "node[N]", "E_DUP"
        yield "dynamic", "for i in N", "for i in words", "E_CONST"
        yield "empty", "for i in N", "for k in 0 {let ignored[k] = missing} for i in N", None
        yield ("cycle", "drive total",
               "inst again = sum_tree[N = N + 1, W = W](words = cat(zeros, words)) drive total",
               "E_CYCLE")
        yield "live", "for i in N", "for k in 1 {let ignored[k] = missing} for i in N", "E_NAME"
        leaf = "let node[N + i] = cat(zeros, slice(words, W * (i + 1) - 1, W * i))"
        yield ("omit_tail", leaf,
               "if i == N - 1 {let node[N + i]:uint[W + bits(N - 1)] = 0} else {" + leaf + "}",
               "E_MISMATCH")
        # Addition cannot observe a pure permutation. Duplicating the neighbor must fail.
        yield "swap", leaf, ("if i == 0 {" + leaf.replace("N + i", "N + 1") +
                             "} else { if i == 1 {" + leaf.replace("N + i", "N") +
                             "} else {" + leaf + "} }"), None
        yield ("neighbor", leaf,
               "if i == 1 {let node[N + i] = node[N]} else {" + leaf + "}", "E_MISMATCH")
        yield "runtime_index", "node[1]", "node[words]", "E_CONST"
    elif name == "crossbar":
        yield "reversed", "if L == 1", "if L == 2", "E_MISMATCH"
        yield "alias", "sel[j] < N", "sel[j] <= N", "E_MISMATCH"
    else:
        yield "wrong_direction", "src.valid = v[i]", "src.ready = v[i]", "E_PORT"
        yield "duplicate", "drive dst.data", "drive dst.valid = 0 drive dst.data", "E_DUP"
        yield "unbound", "src.data = d[i]", "src = src", "E_PORT"
        yield "same_width", TRANSFER, "src.valid = back[i], dst.ready = v[i]", "E_MISMATCH"
        yield "wrong_stop", "stop, i)", "stop, N - i - 1)", "E_MISMATCH"
        yield "priority", "load ? fresh : dst.ready ? empty", "dst.ready ? empty : load ? fresh", "E_MISMATCH"


def edited_inputs(work, compiler, case, texts, req):
    for label, old, new, expected in mutations(case.name):
        file = "slot.xum" if label == "priority" else req["top"]
        equal(texts[file].count(old), 1, label)
        changed = texts[file].replace(old, new)
        yield label, dict(req, overlays={str(work / file): changed}), expected
    if case.domains:
        groups, _ = files(case, "grouped")
        key = "slot.xum"
        groups[key] = groups[key].replace("valid: bit, data: uint[W]", "data: uint[W], valid: bit")
        overlay = {str(work / file): body for file, body in groups.items()}
        yield "record_order", dict(req, overlays=overlay), "E_TYPE"
        path = work / "domains.xum"
        path.write_text((HERE / path.name).read_text())
        good = dict(version=1, top=path.name, emit=EMIT)
        baseline, = session(work, compiler, [good])
        equal(baseline["ok"], True, "dual clock control")
        changed = path.read_text().replace("lane[i] = local", "lane[i] = remote")
        yield "cdc", dict(good, overlays={str(path): changed}), "E_CDC"
    for k in case.params:
        yield f"zero_{k}", dict(req, params={**case.params, k: 0}), "E_PARAM"
    if case.name == "crossbar":
        for k, v in (("L", 3), ("K", 2)):
            yield f"bad_{k}", dict(req, params={**case.params, k: v}), "E_CONSTRAINT"


def edit_cycle(work, compiler, case):
    results = {}
    texts, req = files(case, "native")
    for name, text in texts.items():
        (work / name).write_text(text)
    (work / "vectors.jsonl").write_text(vectors_text(case))
    if case.domains:
        results["wiring"] = wiring(work, compiler, case, texts, req)
    req.update(sim="vectors.jsonl", emit=EMIT)
    for label, changed, expected in edited_inputs(work, compiler, case, texts, req):
        clean, = session(work, compiler, [changed])
        initial, hot, restored = session(work, compiler, [req, changed, req])
        equal((initial["ok"], restored["ok"]), (True, True), label)
        for key in ("trace", "artifacts"):
            if restored[key] != initial[key]:
                raise ValueError(f"{label}: stale {key} on rollback")
        equal((hot["ok"], clean["ok"]), (not expected, not expected), label)
        if expected:
            diag = hot["diagnostic"]
            equal(diag, clean["diagnostic"], label)
            equal(diag["code"], expected, label)
            pos = diag["primary"]
            if not pos or pos["column"] >= pos["end_column"]:
                raise ValueError(f"{label}: bad source location")
            if expected == "E_MISMATCH":
                equal(hot["trace"], clean["trace"], label)
                event = diag["event"]
                first = event["index"] - 1
                equal(hot["trace"], initial["trace"][:first], label)
                equal(initial["trace"][first][event["phase"]][event["signal"]], event["expected"], label)
            results[label] = diag
        else:
            equal(hot["trace"], initial["trace"], label)
            if hot["artifacts"] != clean["artifacts"]:
                raise ValueError(f"{label}: cold/hot artifact discrepancy")
            results[label] = dict(ok=True)
    return results


def resize(work, compiler, group):
    texts, request = files(group[0], "native")
    for name, text in texts.items():
        (work / name).write_text(text)
    if group[0].domains:
        # Keep W fixed across the first resize so the leaf remains reusable.
        group.insert(1, pipeline(5, 8)[0])
    steps = []
    for i, case in enumerate(group):
        sample = f"stim{i}.jsonl"
        (work / sample).write_text(vectors_text(case))
        steps.append(dict(request, params=case.params, emit=EMIT, sim=sample))
    requests = steps + steps[-2::-1]
    trail = []
    for req, hot in zip(requests, session(work, compiler, requests)):
        cold, = session(work, compiler, [req])
        if not (hot["ok"] and hot["artifacts"] == cold["artifacts"] and
                hot["trace"] == cold["trace"]):
            raise ValueError(f"resize mismatch for {req}")
        trail.append(dict(params=req["params"], rebuilt=hot["rebuilt"], reused=hot["reused"],
                          plan_reused=hot["plan_reused"]))
    if group[0].domains:
        for step in (trail[1], trail[-1]):
            equal(step["reused"], ["slot$W$8"], "reusable leaf on resize")
            equal(step["rebuilt"], ["pipeline"], "changed topology")
    return trail


def run(compiler):
    results = {}
    all_cases = [case for case, _ in cases()]
    for top in MANUAL:
        group = [c for c in all_cases if c.name == top]
        equal(group[0].params, MANUAL[top], top)
        with TemporaryDirectory(prefix="xumi-96-") as folder:
            work = Path(folder)
            results[top] = edit_cycle(work, compiler, group[0])
            results[top]["resize"] = resize(work, compiler, group)
    return results
