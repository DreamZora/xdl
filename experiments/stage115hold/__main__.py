"""Replay the independent named-payload dispatch and undo operations."""
from experiments.holdout import submitted
import argparse
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
from subprocess import PIPE, Popen
from tempfile import TemporaryDirectory

from experiments.constant_math.hold.checks import invoke, simulate, successful, trace
from experiments.constant_math.hold.hardware import FORMATS, hardware
from experiments.stage39c import require
from .oracle import dispatch, panel, undo_checks

HERE = Path(__file__).resolve().parent


def setup(work, exe, arm, folder, case):
    for source in (HERE / folder / arm).glob("*.xum"):
        (work / source.name).write_bytes(source.read_bytes())
    top = case.top + ".xum"
    leaves = sorted(p.name for p in work.glob("*.xum") if p.name != top)
    args = [exe, top]
    for name in leaves:
        args.extend(["--lib", name])
    return args, leaves


def exercise(work, args, case):
    simulate(work, args, case)
    graph = json.loads(successful(work, [*args, "--emit", "ir"]))
    units = graph["definitions"]
    inst = units[case.top]["instances"]
    if case.top == "dispatch":
        require(inst["s_west"]["definition"] == inst["s_east"]["definition"] !=
                inst["s_event"]["definition"], "bad specialization sharing")
    require(len(units) == 3, "expected two payload definitions and a parent")
    grade = {fmt: hardware(work, args, case, fmt)[1] for fmt in FORMATS}
    require(all(cost["ff"] == 12 for cost in grade.values()), grade)
    return dict(definitions=len(units), instances=len(inst), cycles=len(case.rows), costs=grade)


def first(case, bad):
    for i, (left, right) in enumerate(zip(case.rows, bad.rows, strict=True), 1):
        for key, want in left["expect"].items():
            got = right["expect"][key]
            if want != got:
                return dict(index=i, phase="after", signal=key, expected=want, actual=got)
    raise ValueError("missing negative control")


def faults(work, args, leaves, arm, case):
    path = work / args[1]
    original = path.read_text()
    request = dict(version=1, top=path.name, libs=leaves,
                   emit=["signature", "ir", "netmap", *FORMATS], sim="vectors.jsonl")
    (work / request["sim"]).write_text("".join(json.dumps(r) + "\n" for r in case.rows))
    request_text = json.dumps(request) + "\n"
    cmd = [args[0], "--session-v1"]
    faults = {}
    with Popen(cmd, cwd=work, stdin=PIPE, stdout=PIPE, text=True) as proc:

        def submit(fail=False):
            proc.stdin.write(request_text)
            proc.stdin.flush()
            hot = json.loads(proc.stdout.readline())
            result = invoke(work, cmd, request_text)
            require(result.returncode == int(fail) and not result.stderr, result.stderr)
            cold = json.loads(result.stdout)
            for field in ("ok", "trace", "artifacts", "diagnostic"):
                require(hot.get(field) == cold.get(field), f"cold vs hot difference: {field}")
            if not fail:
                require(hot["trace"] == trace(case), "stale replay")
            return hot

        good = submit()
        require(submit()["plan_reused"], "missing plan hit")
        changes = {
            "mixed": (path, "d = d_event", "d = d_east"),
            "swapped": (path, "d = d_west", "d = d_east"),
        }
        if arm == "plain":
            changes["reordered"] = (work / "slot_parcel.xum", "priority_id: bit, dest: Route",
                                    "dest: Route, priority_id: bit")
        for name, (target, old, new) in changes.items():
            data = target.read_text()
            require(data.count(old) == 1, old)
            target.write_text(data.replace(old, new))
            error = submit(fail=True)["diagnostic"]
            if name == "swapped":
                shifted = dispatch(swapped=True)[0]
                diff = first(case, shifted)
                require(error["code"] == "E_MISMATCH" and all(error["event"][k] == v
                        for k, v in diff.items()), error)
                exercise(work, args, shifted)
                faults[name] = diff
            else:
                require(error["code"] == "E_TYPE", error)
                at = error["primary"]
                line = (work / at["file"]).read_text().splitlines()[at["line"]-1]
                token = line[at["column"]-1:at["end_column"]-1]
                require(token == ("d_east" if name == "mixed" else "d_west"), (token, error))
                faults[name] = dict(at=at, code=error["code"], token=token)
            target.write_text(data)
            require(submit()["artifacts"] == good["artifacts"], "stale build after recovery")
        proc.stdin.close()
    require(proc.returncode == 1 and path.read_text() == original, "session exit or rollback")
    return faults


def parcel(work, exe, arm):
    case, counts = dispatch()
    args, leaves = setup(work, exe, arm, "parcel", case)
    return dict(leaves=len(leaves), counts=counts, run=exercise(work, args, case),
                faults=faults(work, args, leaves, arm, case))


def check_template(work, args):
    old, new = panel(original=True), panel()
    simulate(work, args, old)
    diff = first(new, old)
    result = invoke(work, [*args, "--sim", "-"], "".join(json.dumps(r)+"\n" for r in new.rows))
    require(result.returncode == 1 and
            f"E_MISMATCH: sample {diff['index']} phase=after" in result.stderr, result.stderr)
    return diff


def edit(work, exe, arm):
    case = panel()
    args, leaves = setup(work, exe, arm, "edit", case)
    change = check_template(work, args)
    folders = sorted((submitted(HERE / "answers") / arm).iterdir())
    require(0 < len(folders) <= 3, "missing or extra draft")
    drafts = []
    total = 0
    for i, folder in enumerate(folders, 1):
        require(folder.name == str(i), "wrong draft order")
        require({p.name for p in folder.iterdir()} == {*leaves, "start", "end"}, "file scope")
        ns = int((folder / "end").read_text()) - int((folder / "start").read_text())
        require(ns >= 0, ns)
        total += ns
        added = removed = 0
        outside = []
        for leaf in leaves:
            before = (HERE / "edit" / arm / leaf).read_text()
            answer = (folder / leaf).read_text()
            for kind, a, b, c, d in SequenceMatcher(None, before.splitlines(), answer.splitlines()).get_opcodes():
                if kind != "equal":
                    added += d-c
                    removed += b-a
            front = before[:before.index("        reg shown")]
            tail = before[before.index("        drive q"):]
            if (not answer.startswith(front) or not answer.endswith(tail)
                    or len(re.findall(r"\breg\b", answer)) != 2 or "pack(" in answer):
                outside.append(leaf)
            (work / leaf).write_text(answer)
        result = invoke(work, [*args, "--emit", "ir"])
        drafts.append(dict(ns=ns, added=added, removed=removed, outside=outside,
                           diagnostic=result.stderr.strip()))
        if not result.returncode:
            require(i == len(folders), "repair after public compiler success")
    report = dict(template_fault=change, leaves=len(leaves), drafts=drafts, total_ns=total)
    if result.returncode or outside or total > 900_000_000_000:
        return report | dict(passed=False)
    try:
        return report | dict(passed=True, run=exercise(work, args, case))
    except ValueError as e:
        return report | dict(passed=False, reason=str(e))


def post_submission(work, exe, arm):
    case = undo_checks()
    args, leaves = setup(work, exe, arm, "edit", case)
    final = sorted((submitted(HERE / "answers") / arm).iterdir())[-1]
    for leaf in leaves:
        (work / leaf).write_bytes((final / leaf).read_bytes())
    result = exercise(work, args, case)

    # Without the undo mux the original 512 observations still pass.
    target = work / ("display_style.xum" if arm == "plain" else "display.xum")
    source = target.read_text()
    broken = source.replace("back ? history : shown", "shown")
    require(broken != source, "undo fault not injected")
    target.write_text(broken)
    simulate(work, args, panel())
    reject = invoke(work, [*args, "--sim", "-"],
                    "".join(json.dumps(r)+"\n" for r in case.rows))
    require(reject.returncode == 1 and "E_MISMATCH: sample 5 phase=after signal=layout_out" in
            reject.stderr, reject.stderr)
    target.write_text(source)
    simulate(work, args, case)
    return result | dict(broken_undo_first=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    report = {}
    for arm in ("plain", "typed"):
        report[arm] = {}
        for check in (parcel, edit):
            with TemporaryDirectory() as temp:
                report[arm][check.__name__] = check(Path(temp), args.candidate.resolve(), arm)
        if report[arm]["edit"]["passed"]:
            with TemporaryDirectory() as temp:
                report[arm]["undo"] = post_submission(Path(temp), args.candidate.resolve(), arm)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
