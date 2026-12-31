"""Evaluate the frozen ledger migration and both independent edits."""
from experiments.holdout import submitted
import argparse
from dataclasses import replace
from difflib import SequenceMatcher
import json
from pathlib import Path
from subprocess import PIPE, Popen
import re
from tempfile import TemporaryDirectory

from experiments.constant_math.hold.checks import (
    command, invoke, session, simulate, successful, trace,
)
from experiments.constant_math.hold.fixtures import clock
from experiments.constant_math.hold.hardware import FORMATS, hardware
from experiments.stage39c import require
from .oracle import ALIGN, LEDGER, align

HERE = Path(__file__).resolve().parent


def apply(work, exe, arm, cases):
    report = []
    for case in cases:
        args = command(exe, case.top + ".xum", case.params)
        if case.top == "ledger":
            args += ["--lib", "adjust.xum"]
        signature = json.loads(successful(work, [*args, "--emit", "signature"]))
        for side, widths in (("inputs", case.inputs), ("outputs", case.outputs)):
            wire = {"clk": "clock"} if side == "inputs" else {}
            for p, w in widths.items():
                wire[p] = "bit" if p in ("rst", "take", "tie", "up", "down") else f"{arm}[{w}]"
            actual = {k: v["type"] for k, v in signature[side].items()}
            require(actual == wire, (actual, wire))
        simulate(work, args, case)
        outputs = {fmt: hardware(work, args, case, fmt)[1] for fmt in FORMATS}
        report.append(dict(width=case.params["W"], samples=len(case.rows), costs=outputs))
    return report


def transaction(work, exe, requests, status=0):
    cmd = [exe, "--session-v1"]
    result = invoke(work, cmd, "".join(json.dumps(row)+"\n" for row in requests))
    require(result.returncode == status and not result.stderr, (result.returncode, result.stderr))
    replies = [json.loads(row) for row in result.stdout.splitlines()]
    require(len(requests) == len(replies), "incomplete replies")
    return replies


def ledger(work, exe, arm):
    for name in ("ledger.xum", "adjust.xum"):
        (work/name).write_bytes((HERE/"ledger"/arm/name).read_bytes())
    settings = []
    refs = []
    for case in LEDGER:
        vectors = f'inputs{case.params["W"]}.jsonl'
        (work/vectors).write_text("".join(json.dumps(r)+"\n" for r in case.rows))
        req = dict(version=1, top="ledger.xum", libs=["adjust.xum"], params=case.params,
                   emit=["signature", "ir", *FORMATS, "netmap"], sim=vectors)
        cold, = transaction(work, exe, [req])
        require(cold["ok"] and cold["trace"] == trace(case), "cold ledger failure")
        settings.append(req)
        refs.append(cold)
    ids = [0, 0, *range(1, len(settings)), 0]
    hot = transaction(work, exe, [settings[i] for i in ids])
    for n, (i, reply) in enumerate(zip(ids, hot, strict=True)):
        require(reply["ok"] and reply["trace"] == refs[i]["trace"] and
                reply["artifacts"] == refs[i]["artifacts"], "stale incremental output")
        require(len(reply["rebuilt"]) == (0 if n == 1 else 2)
                and reply["plan_reused"] == (n == 1), "invalidation")
    return settings[0], refs


def preflight(work, exe, arm):
    template = (HERE/"edit"/(arm+".xum")).read_text()
    (work/"align_point.xum").write_text(template)
    first = []
    for c in ALIGN:
        original = align(c.params["W"], True)
        args = command(exe, "align_point.xum", c.params)
        simulate(work, args, original)
        n = next(i for i, (a, b) in enumerate(zip(original.rows, c.rows, strict=True), 1) if a != b)
        rows = "".join(json.dumps(r)+"\n" for r in c.rows)
        reject = invoke(work, [*args, "--sim", "-"], rows)
        require(reject.returncode == 1 and f"E_MISMATCH: sample {n} phase=after" in reject.stderr,
                reject.stderr)
        first.append(n)
    return first


def score(work, exe, arm):
    first = preflight(work, exe, arm)
    folders = sorted((submitted(HERE / "answers")/arm).iterdir())
    require(0 < len(folders) <= 3, "submission count")
    template = (HERE/"edit"/(arm+".xum")).read_text()
    lead = template[:template.index("        next selected")]
    tail = template[template.index("\n\n        drive chosen"):]
    elapsed = 0
    drafts = []
    for n, folder in enumerate(folders, 1):
        require(folder.name == str(n), "missing draft")
        elapsed_ns = int((folder/"end").read_text()) - int((folder/"start").read_text())
        require(elapsed_ns >= 0, "negative elapsed")
        elapsed += elapsed_ns
        answer = (folder/"align_point.xum").read_text()
        diff = SequenceMatcher(None, template.splitlines(), answer.splitlines()).get_opcodes()
        changed = [step for step in diff if step[0] != "equal"]
        body = re.sub("//[^\n]*", "", answer[len(lead):-len(tail)])
        outside = (not answer.startswith(lead) or not answer.endswith(tail)
                   or bool(re.search(r"\b(reg|inst|fn|for|drive|as_sint|as_uint)\b", body)))
        resp = invoke(folder, [exe, "align_point.xum", "--emit", "ir"])
        drafts.append(dict(elapsed_ns=elapsed_ns, outside=outside, diagnostic=resp.stderr.strip(),
                           added=sum(d-c for _, _, _, c, d in changed),
                           removed=sum(b-a for _, a, b, _, _ in changed)))
        if not resp.returncode:
            require(n == len(folders), "repair after compilation")
    record = dict(template_first_difference=first, drafts=drafts, total_ns=elapsed)
    if resp.returncode or outside or elapsed > 900_000_000_000:
        return record | dict(passed=False)
    file = "align_point.xum"
    (work/file).write_text(answer)
    try:
        session(work, exe, file, [c.params for c in ALIGN], ALIGN)
        report = apply(work, exe, arm, ALIGN)
    except ValueError as e:
        return record | dict(passed=False, reason=str(e))
    return record | dict(passed=True, results=report)


def mutated(case, fault):
    rows = []
    for row in case.rows:
        pins, actual = row["inputs"], row["expect"].copy()
        if fault == "inclusive" and pins["take"] and not pins["rst"]:
            if actual["total"] == pins["limit"]:
                old = row["before"]["total"]
                # In a tie, crossing means the prior value was at or below the threshold.
                top_bit = 1 << case.params["W"]
                actual["up"] = int((old ^ top_bit) <= (pins["limit"] ^ top_bit))
        elif fault == "retained" and not pins["take"] and not pins["rst"]:
            actual = rows[-1]["expect"]
        clock(rows, pins, actual)
    return replace(case, rows=rows)


def first(case, bad):
    for i, (left, right) in enumerate(zip(case.rows, bad.rows, strict=True), 1):
        for key in case.outputs:
            want = left["expect"][key]
            got = right["expect"][key]
            if want != got:
                return dict(index=i, phase="after", signal=key, expected=want, actual=got)
    raise ValueError("invisible mutation")


def faults(work, exe, req, good):
    top = work/"ledger.xum"
    data = top.read_text()
    failures = {}
    with Popen([exe, "--session-v1"], stdin=PIPE, stdout=PIPE, text=True, cwd=work) as proc:
        def submit(failed=False):
            proc.stdin.write(json.dumps(req) + "\n")
            proc.stdin.flush()
            hot = json.loads(proc.stdout.readline())
            cold, = transaction(work, exe, [req], int(failed))
            for key in ("ok", "artifacts", "diagnostic", "trace"):
                require(hot.get(key) == cold.get(key), f"{key} differs after edit")
            if not failed:
                require(hot["artifacts"] == good["artifacts"] and hot["trace"] == good["trace"],
                        "failed rollback")
            return hot

        submit()
        changes = {
            "mixed": data.replace("trim = trim", "trim = as_uint(trim)"),
            "inclusive": data.replace("delta.amount > limit", "delta.amount >= limit"),
            "retained": re.sub(r"next (\w+_q) = take & (.+)", r"next \1 = take ? (\2) : \1", data),
        }
        require(changes["retained"].count("take ?") == 3, "hold both flags")
        for name, changed in changes.items():
            require(changed != data, "missing fault site")
            top.write_text(changed)
            diag = submit(failed=True)["diagnostic"]
            if name == "mixed":
                at = diag["primary"]
                line = changed.splitlines()[at["line"]-1]
                token = line[at["column"]-1:at["end_column"]-1]
                require(diag["code"] == "E_TYPE" and at["file"] == top.name and token == "as_uint", diag)
                failures[name] = dict(code=diag["code"], at=at, token=token, message=diag["message"])
            else:
                case = mutated(LEDGER[0], name)
                expected = first(LEDGER[0], case)
                require(diag["code"] == "E_MISMATCH" and all(diag["event"][key] == value
                        for key, value in expected.items()), diag)
                failures[name] = expected
                args = [exe, top.name, "--lib", "adjust.xum"]
                simulate(work, args, case)
                for fmt in FORMATS:
                    hardware(work, args, case, fmt)
            top.write_text(data)
            submit()
        proc.stdin.close()
    return failures


def control(work, exe):
    # Post-submission control, using the explicit arm's two-comparator algorithm.
    name = "align_point.xum"
    (work/name).write_bytes((HERE/"control"/name).read_bytes())
    return apply(work, exe, "sint", ALIGN)


def decompose(work, exe):
    # Separate sign-aware ordering from doubling the same input.
    original = (HERE/"control"/"align_point.xum").read_text()
    explicit = """let neg_a = bit_at(anchor_a, W - 1)
        let neg_b = bit_at(anchor_b, W - 1)
        let neg_sum = bit_at(anchor_sum, W)
        let neg_probe = bit_at(twice_probe, W)
        let a_lower = (neg_a ^ neg_b) ? neg_a : (as_uint(anchor_a) < as_uint(anchor_b))
        let below_mid = (neg_probe ^ neg_sum) ? neg_probe :
                        (as_uint(twice_probe) < as_uint(anchor_sum))"""
    start = original.index("let a_lower")
    stop = original.index("\n        let same_distance")
    ordered = original[:start] + explicit + original[stop:]
    cases = [case for case in ALIGN if case.params["W"] in (3, 9)]
    rows = {}
    for label, source in (("ordered", ordered), ("doubled", original), ("both", ordered)):
        if label != "ordered":
            source = source.replace("probe +& probe", "as_sint(as_uint(probe) +& as_uint(probe))")
        (work/"align_point.xum").write_text(source)
        rows[label] = apply(work, exe, "sint", cases)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    base, cand = args.baseline.resolve(strict=True), args.candidate.resolve(strict=True)
    report = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        _, base_rows = ledger(work, base, "uint")
        _, current_rows = ledger(work, cand, "uint")
        for old, new in zip(base_rows, current_rows, strict=True):
            require(old["artifacts"] == new["artifacts"], "ledger bit-pattern output changed")
        original = apply(work, cand, "uint", LEDGER)
        req, signed = ledger(work, cand, "sint")
        injected = faults(work, cand, req, signed[0])
        migrated = apply(work, cand, "sint", LEDGER)
        report["ledger"] = dict(uint=original, sint=migrated, faults=injected)
        report["edit"] = {arm: score(work, cand, arm) for arm in ("uint", "sint")}
        report["control"] = control(work, cand)
        report["decompose"] = decompose(work, cand)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    require(all(r["passed"] for r in report["edit"].values()), "failed submission")


if __name__ == "__main__":
    main()
