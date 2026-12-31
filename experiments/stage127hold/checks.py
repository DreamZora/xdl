"""Independent outcome checks for the two blind tasks."""
from experiments.holdout import submitted
from difflib import SequenceMatcher
import json
from pathlib import Path

from experiments.iteration.standalone import isolated_run
from experiments.stage39c import require

from .edit.public import grade, simulate, vector_text
from .hardware import monitored, synthesize, thermal_trace
from .oracle import FAULTS, SEAT, THERMAL, UNKNOWN, seat_trace, thermal

HERE = Path(__file__).parent


def equal(where, actual, expected):
    require(actual == expected, f"{where}: expected {expected}, got {actual}")


def history(rows):
    """Count only opportunities to test a complete previous sample."""
    loaded = held = waits = clears = 0
    previous = None
    for v, frame in zip(rows, seat_trace(rows), strict=True):
        if not v["rst_n"] or v["flush"]:
            clears += v["rst_n"]
            previous = None
        elif v["run"] and not v["linked"]:
            previous = None
        elif v["run"]:
            if previous:
                loaded += previous[0]
                held += previous[1]
            pins = frame["before"]
            waiting = pins["offered"] and not v["arrive"]
            waits += waiting
            previous = pins["accepted"], waiting
    return dict(loaded=loaded, hold=held, occupied=held, stall=waits, cleared=clears)


def mutated(text, old, new):
    equal("mutation site", text.count(old), 1)
    return text.replace(old, new)


def verify(run, rows, code, mode="--sim"):
    data = vector_text(rows).encode()
    report = json.loads(run("reservations.xum", "--verify", mode, "-", data=data, status=code))
    equal("rows", report["rows"], len(rows))
    first = report["first"]
    prefix = rows[:first["row"]] if first else []
    equal("replay prefix", report["replay"], [{"inputs": v} for v in prefix])
    return report


def seat_cases(xumi, path, run):
    results = {}
    for name, (rows, status, triggers, failure, cancelled, reset, lost) in SEAT.items():
        equal(name, simulate(xumi, path, rows), list(seat_trace(rows)))
        if name in ("edge", "late"):
            short = (HERE / "seat" / (name + ".jsonl")).read_text()
            equal(name, list(map(json.loads, short.splitlines())), [{"inputs": v} for v in rows])
        code = {"failed": 1, "assumption_failed": 1, "truncated": 2}.get(status, 0)
        report = verify(run, rows, code)
        rules = {r["name"]: r for r in report["rules"]}
        response = rules["response"]
        want = dict(status=status, triggered=triggers, cancelled=cancelled, reset_cancelled=reset,
                    interrupted=lost, pending=int(status == "truncated"),
                    hits=triggers - cancelled - lost - int(status in ("failed", "truncated")))
        equal(name, {key: response[key] for key in want}, want)
        first = response["first"]
        equal(name, first and first["row"], failure)
        if status == "failed":
            equal(name, report["first"], first)
            equal(name, (first["trigger"], first["phase"], first["reason"]), (2, "before", "deadline"))
        if status == "assumption_failed":
            equal(name, first["reason"], "require")
        if name == "assume":
            equal(name, rules["admission"]["first"]["row"], failure)
        if name == "quiet":
            equal(name, rules["stall"]["status"], "uncovered")
        counts = history(rows)
        for rule, expected in counts.items():
            equal((name, rule), rules[rule]["hits"], expected)
        results[name] = dict(response=want, first=failure, history=counts)
    unknown = verify(run, UNKNOWN, 2, "--events")
    first = unknown["first"]
    equal("uninitialized", (unknown["status"], first["row"], first["values"]["busy"]),
          ("unknown", 2, None))
    return results


def first_pin_difference(samples, rows):
    for actual, expected in zip(samples, seat_trace(rows), strict=True):
        for phase in ("before", "after"):
            for pin, value in (expected[phase] or {}).items():
                observed = actual[phase][pin]
                if observed != value:
                    return dict(row=expected["sample"], phase=phase, pin=pin,
                                expected=value, actual=observed)
    raise ValueError("undetected reservation fault")


def reservations(xumi, work):
    path = work / "reservations.xum"
    text = (HERE / "seat" / path.name).read_text()
    plain = text.split("\n    verify ", 1)[0] + "}\n"
    monitored(xumi, path, plain, text)
    run = isolated_run(work, xumi)
    cases = seat_cases(xumi, path, run)
    faults = {}
    for name, (old, new, case, rule, row) in FAULTS.items():
        rows = SEAT[case][0]
        monitored(xumi, path, mutated(plain, old, new), mutated(text, old, new))
        difference = first_pin_difference(simulate(xumi, path, rows), rows)
        report = verify(run, rows, 1)
        first = report["first"]
        phase = "after" if rule == "cleared" else "before"
        equal(name, (report["status"], first["name"], first["row"], first["phase"]),
              ("failed", rule, row, phase))
        where = first["at"]
        line = text.splitlines()[where["line"] - 1]
        equal(name, line[where["column"] - 1:where["end_column"] - 1], rule)
        if rule == "loaded":
            equal(name, (first["history"]["past(tag, 1)"], first["values"]["owner"]), (53, 0))
        elif rule == "hold":
            equal(name, (first["history"]["past(owner, 1)"], first["values"]["owner"]), (53, 14))
        elif rule == "cleared":
            equal(name, first["values"]["busy"], 1)
        else:
            equal(name, (first["trigger"], first["values"]["checked_in"]), (2, 0))
        replay = [item["inputs"] for item in report["replay"]]
        equal(name, verify(run, replay, 1)["first"], first)
        path.write_text(text)
        equal(name, verify(run, rows, 0)["first"], None)
        equal(name, simulate(xumi, path, rows), list(seat_trace(rows)))
        faults[name] = dict(pin=difference, assertion=first)
    return dict(cases=cases, faults=faults, synthesis=synthesize(xumi, path))


def changes(start, answer):
    old = start.read_text().splitlines()
    new = answer.read_text().splitlines()
    added = removed = 0
    for kind, a, b, c, d in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if kind != "equal":
            removed += b - a
            added += d - c
    return dict(added=added, removed=removed)


def thermal_edits(xumi, work):
    edit = HERE / "edit"
    path = work / "thermal.xum"
    explicit = edit / "explicit.py"
    native = edit / "native.xum"
    plain = (edit / path.name).read_text()
    monitored(xumi, path, plain, native.read_text())

    cases = {}
    for name, (symbols, alarms, first) in THERMAL.items():
        rows = list(thermal(symbols))
        equal(name, simulate(xumi, path, rows), list(thermal_trace(rows)))
        start = grade(xumi, explicit, rows)
        equal((name, "before edit"), grade(xumi, native, rows), start)
        cases[name] = dict(start=start, expected=(len(alarms), first))

    edits = {}
    answers = submitted(HERE / "answers")
    for arm, start in (("explicit", explicit), ("native", native)):
        drafts = sorted((answers / arm).glob("*" + start.suffix))
        require(1 <= len(drafts) <= 3, arm)
        reports = []
        for draft in drafts:
            if arm == "native":
                text = draft.read_text()
                require(text.startswith(plain[:-2]), "changed the thermal relay")
                monitored(xumi, path, plain, text)
            failures = {}
            for name, (symbols, *_) in THERMAL.items():
                trial = grade(xumi, draft, list(thermal(symbols)))
                if trial != cases[name]["expected"]:
                    failures[name] = trial
            reports.append(dict(changes=changes(start, draft), failures=failures))
        edits[arm] = reports
        require(not reports[-1]["failures"], f"{arm}: {reports[-1]}")
        rows = list(thermal(THERMAL["boundary"][0]))
        old, new = ("within 2", "within 1") if arm == "native" else ("tick + 2", "tick + 1")
        altered = work / ("short" + start.suffix)
        altered.write_text(mutated(drafts[-1].read_text(), old, new))
        # The fourth row pauses the clock; row five is the next enabled sample.
        equal((arm, "short"), grade(xumi, altered, rows), (1, 5))
        altered.write_text(drafts[-1].read_text())
        equal((arm, "restored"), grade(xumi, altered, rows), (1, None))
    return dict(cases=cases, edits=edits, synthesis=synthesize(xumi, path))
