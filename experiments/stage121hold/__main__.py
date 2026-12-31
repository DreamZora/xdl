"""Recover the crop migration, inject failures and verify both independent frame edits."""
from experiments.holdout import submitted
import argparse
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
from subprocess import PIPE, Popen
from tempfile import TemporaryDirectory

from experiments.constant_math.hold.checks import (
    check_structure, command, invoke, session, simulate, successful, trace,
)
from experiments.constant_math.hold.hardware import FORMATS, hardware
from experiments.stage39c import require
from .oracle import CROPS, EDIT, crop, line

HERE = Path(__file__).resolve().parent


def check_all(work, exe, source, cases):
    name = cases[0].top + ".xum"
    (work / name).write_text(source)
    session(work, exe, name, [c.params for c in cases], cases)
    report = []
    for case in cases:
        args = command(exe, name, case.params)
        ir = json.loads(successful(work, [*args, "--emit", "ir"]))
        nodes = check_structure(case, ir, case.params)
        simulate(work, args, case)
        costs = {fmt: hardware(work, args, case, fmt)[1] for fmt in FORMATS}
        # Every input bit used in the result needs one FF. The high marker
        # of the selected band and the tail are duplicate wires after synthesis.
        ff = (case.inputs["payload"] if case.top == "framer"
              else [3, case.params["BASE"], case.params["BASE"] + 2, 1][case.params["PROFILE"] - 1] + 3)
        for fmt, cost in costs.items():
            require(cost["logic"] == 0 and cost["ff"] == ff, (case.params, fmt, cost))
        report.append(dict(params=case.params, cycles=len(case.rows), state=sum(case.registers.values()),
                           nodes=nodes, costs=costs))
    return report


def crop_edits(work, exe, source):
    case = CROPS[0]
    path = work / "crop.xum"
    vectors = "".join(json.dumps(row)+"\n" for row in case.rows)
    (work / "sim.jsonl").write_text(vectors)
    request = dict(version=1, top=path.name, sim="sim.jsonl",
                   emit=["signature", "ir", "netmap", *FORMATS])
    changes = {
        "first": ("slice(band, W - 1, LAST)", "slice(band, TAIL - 1, 0)"),
        "flags": ("$offset(SIZES, i + 1) - 1", "$offset(SIZES, i)"),
        "pause": ("take ? report : saved", "report"),
        "index": ("$at(SIZES, PROFILE - 1)", "$at(SIZES, $len(SIZES))"),
        "runtime": ("$offset(SIZES, i + 1) - 1", "$offset(SIZES, take)"),
    }
    failures = {}
    with Popen([exe, "--session-v1"], text=True, stdin=PIPE, stdout=PIPE, cwd=work) as proc:
        def submit(params, error=False):
            text = json.dumps(request | dict(params=params))+"\n"
            proc.stdin.write(text)
            proc.stdin.flush()
            reply = json.loads(proc.stdout.readline())
            clean = invoke(work, [exe, "--session-v1"], text)
            require(clean.returncode == int(error), (params, reply.get("diagnostic"), clean.stderr))
            cold = json.loads(clean.stdout)
            for key in ("ok", "artifacts", "diagnostic", "trace"):
                require(reply.get(key) == cold.get(key), (params, key))
            require(reply["ok"] == (not error), reply.get("diagnostic"))
            return reply

        def restore():
            path.write_text(source)
            reply = submit(case.params)
            require(reply["artifacts"] == good["artifacts"] and reply["trace"] == trace(case),
                    "stale result after rollback")

        path.write_text(source)
        good = submit(case.params)
        for param, value, code in (("PROFILE", 5, "E_RANGE"), ("PROFILE", 0, "E_PARAM"),
                                   ("SIZES", 4, "E_PARAM"), ("SIZE", 12, "E_PARAM")):
            diagnostic = submit(case.params | {param: value}, True)["diagnostic"]
            require(diagnostic["code"] == code, diagnostic)
            failures[f"{param}={value}"] = diagnostic["code"]
            restore()
        for fault, (old, new) in changes.items():
            require(old in source, old)
            changed = source.replace(old, new)
            path.write_text(changed)
            diagnostic = submit(case.params, True)["diagnostic"]
            if fault in ("index", "runtime"):
                span = diagnostic["primary"]
                token = changed.splitlines()[span["line"]-1][span["column"]-1:span["end_column"]-1]
                target = ("E_RANGE", "$len") if fault == "index" else ("E_CONST", "take")
                require((diagnostic["code"], token) == target, diagnostic)
                failures[fault] = dict(code=diagnostic["code"], token=token, at=span)
            else:
                bad = crop(5, 3, 3, fault)
                n = next(i for i, (x, y) in enumerate(zip(case.rows, bad.rows, strict=True))
                         if x["expect"] != y["expect"])
                mismatch = dict(index=n+1, phase="after", signal="stamp",
                                expected=case.rows[n]["expect"]["stamp"],
                                actual=bad.rows[n]["expect"]["stamp"])
                require(diagnostic["code"] == "E_MISMATCH" and
                        all(diagnostic["event"][key] == value for key, value in mismatch.items()),
                        diagnostic)
                args = [exe, path.name]
                simulate(work, args, bad)
                for fmt in FORMATS:
                    hardware(work, args, bad, fmt)
                failures[fault] = mismatch
            restore()
        proc.stdin.close()
    return failures


def score(work, exe, arm):
    start = (submitted(HERE / "edit") / f"{arm}.xum").read_text()
    original = work / "framer.xum"
    original.write_text(start)
    for case in EDIT:
        old = line(case.params["BASE"], False)
        args = command(exe, original.name, case.params)
        simulate(work, args, old)
        # Adding one field consumes one extra input and two extra output bits.
        require(old.inputs["payload"] + 1 == case.inputs["payload"] and
                old.outputs["frame"] + 2 == case.outputs["frame"], "unchanged task")

    def immutable(text):
        return (text.split("const", 1)[0],
                text[text.index("]("):text.index("        let") if arm == "scalar" else text.index("        for")],
                text[text.index("        next saved"):])

    folders = sorted((submitted(HERE / "answers") / arm).iterdir())
    require(1 <= len(folders) <= 3, folders)
    results, elapsed = [], 0
    for n, folder in enumerate(folders, 1):
        require(folder.name == str(n), folder)
        answer = (folder / original.name).read_text()
        duration = int((folder / "end").read_text()) - int((folder / "start").read_text())
        require(duration >= 0, duration)
        elapsed += duration
        operations = SequenceMatcher(None, start.splitlines(), answer.splitlines()).get_opcodes()
        changes = [record for record in operations if record[0] != "equal"]
        try:
            wrong = immutable(answer) != immutable(start)
        except ValueError:
            wrong = True
        plain = re.sub("//[^\n]*", "", answer)
        wrong |= bool(re.search(r"\b(inst|fn|import)\b", plain))
        if arm == "list":
            wrong |= not re.search(r"\$at\(PLAN,\s*i\)", plain)
        else:
            wrong |= bool(re.search(r"\bfor\b|\$(at|len|sum|offset)\(", plain))
        response = invoke(folder, [exe, original.name, "--emit", "ir"])
        results.append(dict(ns=duration, added=sum(d-c for _, _, _, c, d in changes),
                            removed=sum(b-a for _, a, b, _, _ in changes),
                            outside=wrong, diagnostic=response.stderr.strip()))
        if response.returncode == 0:
            require(n == len(folders), "no edits after public compile")
    record = dict(drafts=results, elapsed_ns=elapsed)
    if response.returncode or wrong or elapsed > 900_000_000_000:
        return record | dict(passed=False)
    try:
        costs = check_all(work, exe, answer, EDIT)
    except ValueError as exc:
        return record | dict(passed=False, reason=str(exc))
    return record | dict(passed=True, cases=costs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    base, exe = args.baseline.resolve(strict=True), args.candidate.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        old = (HERE / "crop/scalar.xum").read_text()
        new = (HERE / "crop/list.xum").read_text()
        report = dict()
        for arm, src in (("scalar", old), ("list", new)):
            report[arm] = check_all(work, exe, src, CROPS)
        name = "crop.xum"
        (work / name).write_text(old)
        for case in CROPS:
            a = [*command(base, name, case.params), "--emit", "ir"]
            require(successful(work, a) == successful(work, [exe, *a[1:]]), case.params)
        report["faults"] = crop_edits(work, exe, new)
        report["edit"] = {arm: score(work, exe, arm) for arm in ("list", "scalar")}
    print(json.dumps(report, indent=2, ensure_ascii=False))
    require(all(row["passed"] for row in report["edit"].values()), "paired task failure")


if __name__ == "__main__":
    main()
