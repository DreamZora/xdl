"""Replay sorter edits with a temporal queue oracle and generic synthesis."""
from experiments.holdout import submitted
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import json

from experiments.constant_math.hold.checks import successful
from experiments.iteration.standalone import isolated_run
from experiments.stage39c import require
from .oracle import expectations
from .preflight import PUBLIC, WIDTHS, check_design, known

HERE = Path(__file__).resolve().parent
ACCEPT = "offer&ready:ticket,bay,reject"
COMMIT = "commit:receipt,chute"


def writes(case):
    return [(i, dict(receipt=pins["receipt"], chute=pins["chute"]))
            for i, row in enumerate(case.rows[1:], 2)
            if (pins := row["before"])["commit"]]


def verify(report, cases, summary, mode):
    w = summary["width"]
    old = cases["old"]
    new = cases[mode]
    behavior = report["behavior"]
    require(report["format"] == "xumi-diff-v1" and report["changed"], mode)
    for side, cost in (("old", w+3), ("new", 2*(w+3))):
        require(report[side]["metrics"]["register_bits"] == cost, side)
    require(behavior["rows"] == len(old.rows) and behavior["engine"] == "interpreter", mode)
    busy_changes = 0
    for phase, name, start in (("after", "expect", 0), ("before", "before", 1)):
        status = behavior[phase]
        samples = [(a[name], b[name]) for a, b in zip(old.rows[start:], new.rows[start:], strict=True)]
        differences = [(i, pin, a[pin], b[pin]) for i, (a, b) in enumerate(samples, start+1)
                       for pin in a if a[pin] != b[pin]]
        require(status["compared"] == len(samples)*len(old.outputs)
                and status["differences"] == len(differences), status)
        first = status["first_difference"]
        require(first["index"] == differences[0][0] and first["phase"] == phase
                and first["inputs"] == old.rows[first["index"]-1]["inputs"]
                and (first["index"], first["signal"], first["old"], first["new"]) in differences, first)
        busy_changes += sum(pin == "shown" for _, pin, _, _ in differences)

    state = behavior["state"]
    require(state["differences"] == busy_changes and state["compared"] == 2*len(old.rows)-1
            and state["first_difference"]["signal"] == "busy", state)
    accepted, written = behavior["transactions"]
    for channel, count, item in ((ACCEPT, summary["accepted"], accepted),
                                 (COMMIT, summary["commits"], written)):
        require(item["channel"] == channel and item["compared"] == item["old"] == item["new"] == count
                and not item["unknown"] and not item["unmatched_old"] and not item["unmatched_new"], item)
    require(accepted["status"] == "matching" and accepted["shifted"] == 0, accepted)
    paired = list(zip(writes(old), writes(new), strict=True))
    errors = sum(a != b for (_, a), (_, b) in paired)
    require(written["differences"] == errors and written["shifted"] == len(paired)
            and written["first_shift"] == [3, 4], written)

    first = written["first_difference"]
    if mode == "draft":
        (oi, before), (ni, after) = paired[1]
        require(written["status"] == "different" and first["transaction"] == 2
                and first["phase"] == "before" and first["old_index"] == oi
                and first["index"] == first["new_index"] == ni
                and first["old"] == before and first["new"] == after
                and first["old_inputs"] == old.rows[oi-1]["inputs"]
                and first["new_inputs"] == new.rows[ni-1]["inputs"], first)
    else:
        require(written["status"] == "matching" and first is None and not errors, written)
    return errors


def exercise(exe, work, w):
    cases, summary = expectations(w)
    for name in ("old.xum", "draft.xum"):
        (work/name).write_bytes((PUBLIC/name).read_bytes())
    rows = cases["old"].rows
    (work/"traffic.jsonl").write_text("".join(json.dumps(dict(inputs=r["inputs"]))+"\n" for r in rows))
    args = ["diff", "old.xum", "draft.xum", "--json", "-P", f"W={w}"]
    replay = ["--replay-bundle", "case.json"]
    saved = json.loads(successful(work, [exe, *args, "--sim", "traffic.jsonl", "--state", "busy",
                                         "--transaction", ACCEPT, "--transaction", COMMIT,
                                         "--capture", "case.json"]))
    errors = verify(saved, cases, summary, "draft")
    (work/"traffic.jsonl").unlink()
    (work/"old.xum").unlink()
    (work/"draft.xum").unlink()
    run = isolated_run(work, exe)
    offline = json.loads(run("diff", *replay, "--json"))
    require(offline["behavior"] == saved["behavior"] | dict(reproduced=True), "offline replay")
    (work/"old.xum").write_bytes((PUBLIC/"draft.xum").read_bytes())
    (work/"draft.xum").write_bytes((PUBLIC/"old.xum").read_bytes())
    run(*args, *replay, error="E_STALE")
    (work/"old.xum").write_bytes((PUBLIC/"old.xum").read_bytes())
    fixes = {}
    for arm in ("native", "sim"):
        answer = submitted(HERE / "answers")/arm/"1.xum"
        (work/"draft.xum").write_bytes(answer.read_bytes())
        repaired = json.loads(run(*args, *replay))
        require(repaired["behavior"]["baseline_verified"], arm)
        verify(repaired, cases, summary, "fixed")
        with TemporaryDirectory() as tmp:
            fixes[arm] = check_design(Path(tmp), exe, answer, cases["fixed"])
    return dict(width=w, wrong_commits=errors, fixes=fixes)


def check(exe):
    baseline = json.loads((HERE/"baseline.json").read_text())
    require(json.loads(json.dumps(known(exe))) == baseline, "baseline changed")
    before = (PUBLIC/"draft.xum").read_text().splitlines()
    for arm in ("native", "sim"):
        after = (submitted(HERE / "answers")/arm/"1.xum").read_text().splitlines()
        edited = [a.split("=")[0].strip() for a, b in zip(before, after, strict=True) if a != b]
        require(edited == ["next pending", "next route", "next parcel", "next dest"], arm)
    results = []
    for w in WIDTHS:
        with TemporaryDirectory() as tmp:
            results.append(exercise(exe, Path(tmp), w))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    print(json.dumps(check(args.compiler.resolve(strict=True)), indent=2))
