"""Blind movement dispatch, tag upgrade and typed-link regression checks."""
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
from .oracle import depot, report, FAULTS

HERE = Path(__file__).resolve().parent


def prepare(work, exe, folder, case):
    files = sorted((HERE / folder).glob("*.xum"))
    for path in files:
        (work / path.name).write_bytes(path.read_bytes())
    args = [exe, case.top + ".xum"]
    for path in files:
        if path.name != args[1]:
            args.extend(["--lib", path.name])
    return args


def check(work, args, case, ff, orc):
    simulate(work, args, case)
    if orc:
        rows = "".join(json.dumps(row)+"\n" for row in case.rows)
        answer = successful(work, [orc, *args[1:], "--sim", "-", "--engine", "orc"], rows)
        expected = trace(case)
        expected[-1]["engine"] = "orc"
        require(list(map(json.loads, answer.splitlines())) == expected, "ORC trace differs")
    sig = json.loads(successful(work, [*args, "--emit", "signature"]))
    for side, expected in (("inputs", {"clk": 1, **case.inputs}), ("outputs", case.outputs)):
        require({pin: item["width"] for pin, item in sig[side].items()} == expected, side)
    costs = {}
    for fmt in FORMATS:
        _, metrics = hardware(work, args, case, fmt)
        require(metrics["ff"] == ff, (case.top, fmt, metrics))
        costs[fmt] = metrics
    return dict(cycles=len(case.rows), costs=costs)


def faults(work, args, arm, case):
    name = "depot"
    request = dict(version=1, top=args[1], libs=args[3::2],
                   emit=["signature", "ir", "netmap", *FORMATS], sim="rows.jsonl")
    (work / request["sim"]).write_text("".join(json.dumps(row)+"\n" for row in case.rows))
    data = json.dumps(request)+"\n"
    cmd = [args[0], "--session-v1"]
    records = {}
    with Popen(cmd, cwd=work, text=True, stdin=PIPE, stdout=PIPE) as proc:
        def submit(failure=False):
            proc.stdin.write(data)
            proc.stdin.flush()
            reply = json.loads(proc.stdout.readline())
            result = invoke(work, cmd, data)
            require(result.returncode == int(failure) and not result.stderr, result.stderr)
            cold = json.loads(result.stdout)
            for key in ("ok", "artifacts", "trace", "diagnostic"):
                require(reply.get(key) == cold.get(key), f"cold/hot {key}")
            if not failure:
                require(reply["trace"] == trace(case), f"stale trace: {name}")
            return reply

        good = submit()
        require(submit()["plan_reused"], "missing plan reuse")
        units = good["artifacts"]["ir"]["definitions"]
        inst = units[name]["instances"]
        require(inst["x"]["definition"] == inst["y"]["definition"], "rack sharing")
        if arm == "typed":
            entry = units[inst["x"]["definition"]]["signature"]
            require(entry["type_parameters"]["T"] == entry["inputs"]["a_item"]["layout"],
                    "missing layout on generic endpoint")
            require(entry["outputs"]["a_note"]["layout"]["name"] == "Feedback",
                    "reverse layout lost")
        for fault, (module, old, new) in FAULTS.items():
            if arm == "bits" and fault != "swap":
                continue
            path = work / (module + ".xum")
            original = path.read_text()
            require(original.count(old) == 1, fault)
            path.write_text(original.replace(old, new))
            diagnostic = submit(failure=True)["diagnostic"]
            if fault == "swap":
                event = diagnostic["event"]
                require(diagnostic["code"] == "E_MISMATCH" and
                        all(event[k] == v for k, v in dict(index=1, phase="after",
                            signal="west_note", expected=1, actual=2).items()), diagnostic)
            else:
                require(diagnostic["code"] == "E_TYPE", diagnostic)
                pin = diagnostic["primary"]
                token = (work / pin["file"]).read_text().splitlines()[pin["line"]-1][
                    pin["column"]-1:pin["end_column"]-1]
                require(token == "a" and pin["file"] == "depot.xum", diagnostic)
                detail = {"shape": "Move.cells", "enum": "Move.route", "order": "Move field",
                          "reverse": "Feedback field", "raw": "(raw)"}
                require(detail[fault] in diagnostic["message"], diagnostic)
            records[fault] = diagnostic
            path.write_text(original)
            require(submit()["artifacts"] == good["artifacts"], "stale after recovery")
        proc.stdin.close()
    require(proc.returncode == 1, "errors must set an exit code")
    sv = good["artifacts"]["sv"]
    head = sv[sv.index("module depot("):].split(");", 1)[0]
    return records, re.findall(r"(?:input|output) wire (?:\[\d+:0\] )?(\w+)", head)


def changes(folder, answer):
    added = removed = 0
    modified = []
    for file in sorted(folder.glob("*.xum")):
        before, after = file.read_text(), (answer / file.name).read_text()
        if before == after:
            continue
        modified.append(file.name)
        for kind, a, b, c, d in SequenceMatcher(None, before.splitlines(),
                                              after.splitlines(), autojunk=False).get_opcodes():
            if kind != "equal":
                added += d - c
                removed += b - a
    return dict(files=modified, added=added, removed=removed)


def misplaced_flag(work, args, arm, case):
    """Leave the physical width intact but read the flag at the wrong end."""
    path = work / "report.xum"
    text = path.read_text()
    if arm == "typed":
        old, new = "fault: bit, value: uint[5]", "value: uint[5], fault: bit"
    else:
        old, new = "bit_at(item, 5)", "bit_at(item, 0)"
    require(text.count(old) == 1, "missing submitted flag location")
    path.write_text(text.replace(old, new))
    rows = "".join(json.dumps(row)+"\n" for row in case.rows)
    wrong = invoke(work, [*args, "--sim", "-"], rows)
    # The first nonzero tag with bit 0 set and bit 5 clear is 65.
    index = next(i for i, row in enumerate(case.rows, 1) if row["expect"]["dst_item"] == 65)
    message = f"E_MISMATCH: sample {index} phase=after signal=alert expected=0 actual=1"
    require(wrong.returncode == 1 and message in wrong.stderr, wrong.stderr)
    path.write_text(text)
    simulate(work, args, case)
    return message


def run(exe, orc):
    case, counts = depot()
    result = dict(lanes=counts)
    for arm in ("bits", "typed"):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            args = prepare(work, exe, Path("stock") / arm, case)
            station = check(work, args, case, 38, orc)
            station["faults"], station["pins"] = faults(work, args, arm, case)
        before = Path("edit") / arm
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            init = report(original=True)
            args = prepare(work, exe, before, init)
            initial = check(work, args, init, 8, orc)
        submissions = sorted((submitted(HERE / "answers") / arm).iterdir())
        attempts = []
        for idx, draft in enumerate(submissions, 1):
            require(int(draft.name) == idx, "missing draft")
            with TemporaryDirectory() as tmp:
                work = Path(tmp)
                args = prepare(work, exe, draft, report())
                if draft != submissions[-1]:
                    trial = invoke(work, [*args, "--emit", "ir"])
                    require(trial.returncode == 1 and not trial.stdout, "draft unexpectedly passed")
                    attempts.append(trial.stderr.strip())
                else:
                    upgraded = report()
                    final = check(work, args, upgraded, 10, orc)
                    final["misplaced_flag"] = misplaced_flag(work, args, arm, upgraded)
        result[arm] = dict(stock=station, initial=initial, final=final, errors=attempts,
                           changes=changes(HERE / before, submissions[-1]))
    require(len(result["bits"]["stock"]["pins"]) == 18 and
            result["bits"]["stock"]["pins"] == result["typed"]["stock"]["pins"], "pin order")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--orc", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.compiler.resolve(), args.orc.resolve() if args.orc else None),
                     indent=2, ensure_ascii=False))
