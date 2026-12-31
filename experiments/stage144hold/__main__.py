"""Independent point-by-point checks of the admission board and display edits."""
import argparse
from difflib import SequenceMatcher
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.iteration.standalone import isolated_run
from experiments.stage5.runner import edit
from experiments.stage78lang import require
from experiments.stage96.runner import EMIT, equal, session
from experiments.stage107.__main__ import expected, hardware, write_rows

from .oracle import board, FAULTS, panel

HERE = Path(__file__).resolve().parent
FAULT_FIRST = {
    "mirror": (3, "display", 569311141792, 689872211332),
    "priority": (4, "display", 569311141632, 569311141792),
    "sign": (3, "last_late", 1, 0),
    "starting": (3, "pixels", 321560448, 877560260),
}


def mismatch(name, answer, trace):
    require(not answer["ok"] and "artifacts" not in answer, name)
    err = answer["diagnostic"]
    equal(err["code"], "E_MISMATCH", name)
    event = err["event"]
    fields = ("index", "signal", "expected", "actual")
    equal(tuple(event[k] for k in fields), FAULT_FIRST[name], name)
    equal(event["phase"], "after", name)
    equal(answer["trace"], trace[:event["index"]-1], name)
    return {k: event[k] for k in fields}


def require_faults(work, exe, req, source, valid):
    filename = req["top"]
    report = {}
    faults = dict(FAULTS)
    # Additional diagnostic after opening the candidate: reject equal-width
    # aliases directly at the collection site rather than the final erase.
    if "array_collect(" in source:
        faults["collect"] = ("bit_at(load, i) ? incoming[i] : prior[i]", "Shadow.zero", "E_TYPE")
    for name, (before, after, code) in faults.items():
        text = edit(source, before, after)
        bad = dict(req, overlays={str(work / filename): text})
        start, fault, recovered = session(work, exe, [req, bad, req])
        cold, = session(work, exe, [bad])
        equal(fault["diagnostic"], cold["diagnostic"], name)
        for item in (start, recovered):
            require(item["ok"] and item["trace"] == valid["trace"]
                    and item["artifacts"] == valid["artifacts"], name)
        if code == "E_TYPE":
            diag = fault["diagnostic"]
            equal((diag["code"], diag["instance"]), ("E_TYPE", "board"), name)
            require("Ticket" in diag["message"] and "Shadow" in diag["message"], diag)
            at = diag["primary"]
            line = text.splitlines()[at["line"]-1]
            token = "selected" if name == "collect" else "zero"
            equal(line[at["column"]-1:at["end_column"]-1], token, name)
            if name == "collect":
                require("selected[0]" in diag["message"], name)
            require("artifacts" not in fault and not fault.get("trace"), name)
            report[name] = dict(code=code, at=at)
        else:
            report[name] = mismatch(name, fault, valid["trace"])
    return report


def check_layout(ir, top, n):
    arrays = {name: signal for name, signal in ir["signals"].items() if signal["role"] == "register"}
    name, kind = ("held", "Board") if top == "board" else ("shown", "Strip")
    equal(list(arrays), [name], top)
    signal = arrays[name]
    equal(signal["reset_value"], 0, top)
    for item in (signal, ir["signals"]["planned"]):
        layout = item["layout"]
        equal((layout["name"], layout["shape"]), (kind, [n]), name)
        if top == "board":
            ticket = layout["element_layout"]
            equal(ticket["name"], "Ticket", name)
            equal([f["type"] for f in ticket["fields"]], ["bit", "uint[4]", "sint[3]"], name)


def check_program(args, source, top, counts, arm):
    result = {}
    data = board if top == "board" else panel
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        path = work / (top + ".xum")
        path.write_text(source)
        requests = []
        for n in counts:
            filename = str(n) + ".jsonl"
            write_rows(work, data(n)[2], filename)
            requests.append(dict(version=1, top=path.name, params=dict(N=n),
                                 libs=[], emit=EMIT, sim=filename))
        requests.append(requests[0])
        engines = ["interpreter", "orc"] if args.orc or args.static_orc else ["interpreter"]
        for engine in engines:
            variants = [dict(req, engine=engine) for req in requests]
            replies = session(work, args.compiler, [variants[0], *variants])
            first = replies.pop(0)
            require(replies[0]["plan_reused"] and not replies[0]["rebuilt"], top)
            require(first["artifacts"] == replies[-1]["artifacts"]
                    and first["trace"] == replies[-1]["trace"], "undo")
            for req, hot in zip(variants, replies, strict=True):
                n = req["params"]["N"]
                rows = data(n)[2]
                trace = expected(rows)
                trace[-1]["engine"] = engine
                require(hot["ok"], hot.get("diagnostic"))
                equal(hot["trace"], trace, (top, n, engine))
                cold, = session(work, args.compiler, [req])
                require(hot["artifacts"] == cold["artifacts"] and hot["trace"] == cold["trace"],
                        (top, n, engine))
                ir = hot["artifacts"]["ir"]
                check_layout(ir, top, n)
                nodes = len(ir["nodes"])
                entry = result.setdefault(str(n), dict(nodes=nodes, steps=len(rows), engines=[]))
                if engine in entry["engines"]:
                    continue
                entry["engines"].append(engine)
                if top == "board" and n == 5:
                    faults = require_faults(work, args.compiler, req, source, cold)
                    equal(faults, entry.setdefault("faults", faults), (arm, top))
                if args.static_orc:
                    standalone = isolated_run(work, args.compiler, runtime=())
                    if top == "board":
                        before, after, code = FAULTS["identity"]
                        malformed = edit(source, before, after)
                    else:
                        malformed = (HERE / "edit/panel.xum").read_text()
                        code = "E_MISMATCH"
                    bad = dict(req, overlays={"/project/" + path.name: malformed})
                    batch = "".join(json.dumps(item) + "\n" for item in (req, bad, req))
                    raw = standalone("--session-v1", data=batch.encode(), status=1)
                    start, failed, recovered = map(json.loads, raw.splitlines())
                    equal(failed["diagnostic"]["code"], code, (top, n))
                    for valid in (start, recovered):
                        require(valid["ok"] and valid["trace"] == trace, top)
                    require(start["artifacts"] == recovered["artifacts"], top)
        if not args.simulation_only:
            for req, n in zip(requests[:-1], counts, strict=True):
                # The hardware helper compiles a source with default parameters.
                path.write_text(edit(source, "N: pos = 5", f"N: pos = {n}"))
                report, _ = hardware(work, args.compiler, top, req, *data(n))
                for fmt, cost in report["costs"].items():
                    equal(cost["flops"], n * (8 if top == "board" else 6), (top, fmt, n))
                result[str(n)].update(report)
    return result


def review(args, arm):
    start = (HERE / "edit/panel.xum").read_text()
    folder = submitted(HERE / "answers") / arm
    end = (folder / "first.xum").read_text()
    elapsed = int((folder / "end").read_text()) - int((folder / "start").read_text())
    require(0 < elapsed <= 900_000_000_000, (arm, elapsed))
    required = "array_set(" if arm == "original" else "array_collect("
    require(end.count(required) == 1, arm)
    prefix = start.partition("        let image[0]")[0]
    suffix = "        next shown" + start.partition("        next shown")[2]
    require(end.startswith(prefix) and end.endswith(suffix), (arm, "edit outside scope"))
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        path = work / "panel.xum"
        path.write_text(start)
        rows = panel(5, public=True)[2]
        write_rows(work, rows, "public.jsonl")
        req = dict(version=1, top=path.name, sim="public.jsonl", libs=[], emit=EMIT)
        finished = dict(req, overlays={str(path): end})
        base, good = session(work, args.compiler, [req, finished])
        mismatch("starting", base, expected(rows))
        require(good["ok"] and good["trace"] == expected(rows), good.get("diagnostic"))
        path.write_text(end)
        cold, = session(work, args.compiler, [req])
        require(cold["artifacts"] == good["artifacts"] and cold["trace"] == good["trace"], arm)
    added = removed = 0
    for op, i, j, k, m in SequenceMatcher(None, start.splitlines(), end.splitlines()).get_opcodes():
        if op != "equal":
            added += m-k
            removed += j-i
    return dict(changes=dict(added=added, removed=removed), elapsed_ns=elapsed,
                hidden=check_program(args, end, "panel", [1, 3, 8], arm))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--simulation-only", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--static-orc", action="store_true")
    group.add_argument("--orc", action="store_true")
    args = parser.parse_args()
    args.compiler = args.compiler.resolve(strict=True)
    for filename, rows in [("board.jsonl", board(5)[2][:6]),
                           ("edit/public.jsonl", panel(5, public=True)[2])]:
        equal([json.loads(line) for line in (HERE / filename).read_text().splitlines()], rows, filename)
    reports = {}
    for arm in (["original"] if args.baseline else ["original", "parallel"]):
        text = (HERE / arm / "board.xum").read_text()
        reports[arm] = check_program(args, text, "board", [1, 5, 9, 17], arm)
    if not args.baseline:
        reports["edits"] = {arm: review(args, arm) for arm in ("original", "parallel")}
        if not args.simulation_only:
            for n in reports["original"]:
                equal(reports["original"][n]["costs"], reports["parallel"][n]["costs"], n)
            edits = reports["edits"]
            for n in edits["original"]["hidden"]:
                equal(edits["original"]["hidden"][n]["costs"],
                      edits["parallel"]["hidden"][n]["costs"], n)
    print(json.dumps(reports, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
