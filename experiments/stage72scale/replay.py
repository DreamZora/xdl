"""Check CLI traces and cold vs warm V1 at each adjacent limit pair."""
from hashlib import sha256
from itertools import islice
import json
from time import perf_counter_ns

from ..conv.edits.session import memory_kib, session
from ..n4b.scale.native import run
from ..stage7d.check_session import request
from ..stage7d.long_session import apply, encode
from ..stage7d.measure import digest
from .inventory import command, measure


def compare(outputs, vectors, mode):
    total = 0
    for total, row in enumerate(vectors, 1):
        vector = json.loads(row)
        expected = dict(after=vector["expect"])
        if mode == "events":
            expected["event"] = total
        else:
            expected.update(sample=total, before=vector.get("before"))
        if encode(next(outputs)) != encode(expected):
            raise ValueError(f"unexpected observation {total} in {mode}")
    key = "events" if mode == "events" else "samples"
    summary = dict(status="ok", engine="interpreter", checked=total) | {key: total}
    if not total or encode(next(outputs)) != encode(summary) or next(outputs, None) is not None:
        raise ValueError(f"incomplete {mode} replay")
    return total


def rate(cost, samples):
    return cost | dict(samples=samples, per_second=round(samples * 1e9 / cost["ns"], 2))


def cold(compiler, case, charge=None):
    msg = case.msg
    result = measure(case.work, compiler, msg)
    shape = result["shape"]
    if (charge is not None and shape["charged"] != charge) or shape["names"] > 64 << 20:
        raise ValueError(f"unexpected expansion {shape}")
    result["input"] = dict(project=sha256(encode(case.files()).encode()).hexdigest(),
                           request=msg, vectors=digest(case.vectors))
    blocked = shape["charged"] > 1 << 20
    raw, cost = run(case.work, [compiler, *command(msg), "--"+case.mode, case.vectors.name],
                    failure="E_TARGET" if blocked else None)
    if blocked:
        if not cost["diagnostic"].startswith(msg["top"]+":1:8: E_TARGET: ") or (
                "simulation expansion exceeds 1048576 records" not in cost["diagnostic"]):
            raise ValueError(f"unrelated error {cost}")
        result["refused"] = cost
    else:
        with case.vectors.open() as vectors:
            count = compare(map(json.loads, raw.splitlines()), vectors, case.mode)
        result["checked"] = rate(cost, count)
    return result


def prefix(case, length):
    with case.vectors.open() as f:
        return "".join(islice(f, length))


def edits(work, compiler, low, high, mismatch):
    """Send one vector after each repair. Include file saves and JSON decoding."""
    work.mkdir()
    state, evidence = {}, {}
    top = low.msg["top"]
    valid = low.files()
    one = valid | {low.vectors.name: prefix(low, 1)}
    exercise = valid | {low.vectors.name: prefix(low, mismatch[0])}
    steps = [
        ("initial", exercise, None),
        ("fault", exercise | {top: low.fault}, "E_MISMATCH"),
        ("repair", one, None),
    ]
    if high:
        over = high.files() | {high.vectors.name: prefix(high, 1)}
        steps.extend([("overflow", over, "E_TARGET"), ("restore", one, None)])
    results = {}
    with session(work, compiler, errors=True) as warm:
        for label, files, code in steps:
            case = high if label == "overflow" else low
            msg = case.msg | dict(emit=["sv"])
            start = perf_counter_ns()
            apply(work, state, files)
            answer = request(warm, msg)
            elapsed = perf_counter_ns() - start
            state = files
            cost = dict(warm_ns=elapsed, **memory_kib(warm))
            start = perf_counter_ns()
            with session(work, compiler, errors=bool(code)) as fresh:
                clean = request(fresh, msg)
                cost["cold_ns"] = perf_counter_ns() - start
            if code:
                if (answer["ok"] is not False or encode(clean) != encode(answer)
                        or "artifacts" in answer or answer["diagnostic"]["code"] != code):
                    raise ValueError(f"incorrect {label} diagnostic")
                diag = answer["diagnostic"]
                if diag["primary"]["file"] != top:
                    raise ValueError(f"unexpected {label} source {diag['primary']}")
                if code == "E_MISMATCH":
                    evt = diag["event"]
                    if ((evt["index"], evt["phase"], evt["signal"]) != mismatch
                            or evt["actual"] == evt["expected"]
                            or answer["trace"] != results["initial"]["trace"][:mismatch[0]-1]):
                        raise ValueError(f"incorrect swap at {top}")
                    cost["difference"] = {k: v for k, v in evt.items() if k != "inputs"}
                elif "trace" in answer or "simulation expansion exceeds 1048576" not in diag["message"]:
                    raise ValueError("unexpected guard")
                cost.update(code=code, primary=diag["primary"])
            else:
                if (not answer["ok"] or not clean["ok"] or clean["artifacts"] != answer["artifacts"]
                        or encode(answer["trace"]) != encode(clean["trace"])):
                    raise ValueError(f"cold/warm divergence on {label}")
                expected = {"DmaMatrix": {"GrantTail", "DmaMatrix"},
                            "Fabric": {"Bank3", "Fabric"}}
                root = answer["top"]
                changed = expected.get(root, {root}) if label == "restore" else {root}
                if answer["plan_reused"] or (label != "initial" and set(answer["rebuilt"]) != changed):
                    raise ValueError(f"{label} stale or unrelated rebuild in {root}")
                compare(iter(answer["trace"]), files[case.vectors.name].splitlines(), case.mode)
                cost.update(rebuilt=answer["rebuilt"], plan_reused=answer["plan_reused"],
                            reused=answer["reused"],
                            sv_sha256=sha256(answer["artifacts"]["sv"].encode()).hexdigest(),
                            first_sha256=sha256(encode(answer["trace"][0]).encode()).hexdigest())
                if label != "initial" and any(evidence["initial"][k] != cost[k]
                                              for k in ("sv_sha256", "first_sha256")):
                    raise ValueError(f"{label}: failed to restore original")
                results[label] = answer
            evidence[label] = cost
    return evidence
