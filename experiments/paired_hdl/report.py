"""Summarize sealed sessions; never run a compiler or grade a new submission."""
from argparse import ArgumentParser
import csv
from itertools import combinations
import json
from pathlib import Path
from statistics import median


OTHER_LANGUAGES = ("chisel", "spinal", "veryl")
BUDGET_NS = 900_000_000_000


def metrics(record):
    events = record["events"]
    drafts = [e for e in events if e["action"] == "submit"]
    first = drafts[0] if drafts else None
    last = drafts[-1] if drafts else None
    if len(drafts) > 3 or any(e["passed"] for e in drafts[:-1]):
        raise ValueError(f'{record["id"]}: extra submission')
    for i, event in enumerate(drafts, 1):
        score = event["independent"]
        if not (event["number"] == i and 0 <= event["at_ns"] <= event["end_ns"]
                <= score["received_ns"] <= score["begin_ns"] <= score["end_ns"]):
            raise ValueError(f'{record["id"]}: invalid submission timeline #{i}')
        if event["passed"] and not (event["scope"] and event["compiled"]):
            raise ValueError(f'{record["id"]}: contradictory public decision #{i}')

    # Public success closes a session, so only its last submission can qualify.
    public = bool(last and last["passed"])
    verified = public and last["independent"]["ok"]
    end = last["independent"]["end_ns"] if last else None
    completed = verified and end <= BUDGET_NS
    calls = [t for e in events for t in e["tools"]]
    hidden = [t for e in drafts for t in e["independent"]["tools"]]
    reads = [e for e in events if e["action"] == "more"]
    return dict(
        id=record["id"], task=record["task"], kind=record["kind"],
        lang=record["lang"], repetition=record["repetition"],
        attempts=len(drafts), corrections=max(0, len(drafts) - 1),
        first_compile=int(bool(first and first["compiled"])),
        first_public=int(bool(first and first["passed"])),
        first_verified=int(completed and len(drafts) == 1),
        public=int(public), completed=int(completed),
        false_accept=int(public and not verified),
        scope_errors=sum(not e["scope"] for e in drafts),
        compiled_wrong=sum(e["scope"] and e["compiled"] and e["independent"]["compiled"]
                           and not (e["passed"] and e["independent"]["ok"]) for e in drafts),
        public_fail_hidden_pass=sum(not e["passed"] and e["independent"]["ok"] for e in drafts),
        unsubmitted=int(not drafts), late=int(bool(last and end > BUDGET_NS)),
        first_saved_ns=first["at_ns"] if first else None,
        saved_ns=last["at_ns"] if completed else None,
        public_ns=last["end_ns"] if last else None,
        queue_ns=last["independent"]["begin_ns"] - last["independent"]["received_ns"] if last else None,
        oracle_ns=end - last["independent"]["begin_ns"] if last else None,
        elapsed_ns=end if completed else None,
        changed=";".join(last["changed"]) if last else None,
        sites=len(last["changed"]) if last else None, hunks=last["hunks"] if last else None,
        tool_ns=sum(t["wait_ns"] for t in calls), tool_bytes=sum(t["raw"] for t in calls),
        hidden_tool_ns=sum(t["wait_ns"] for t in hidden), hidden_tool_bytes=sum(t["raw"] for t in hidden),
        initial_bytes=events[0]["visible"] if events else 0, more=len(reads),
        extra_bytes=sum(e["visible"] for e in reads),
        source_bytes=sum(e["source"] for e in events), repeated_bytes=sum(e["repeated"] for e in events),
        visible_bytes=sum(e["visible"] for e in events),
    )


def summarize(rows):
    counts = ("attempts", "corrections", "first_compile", "first_public", "first_verified", "public",
              "completed", "false_accept", "scope_errors", "compiled_wrong", "public_fail_hidden_pass",
              "unsubmitted", "late")
    totals = {key: sum(r[key] for r in rows) for key in counts}
    timing = ("first_saved_ns", "saved_ns", "public_ns", "queue_ns", "oracle_ns", "elapsed_ns",
              "tool_ns", "hidden_tool_ns", "sites", "hunks")
    context = ("initial_bytes", "more", "extra_bytes", "source_bytes", "repeated_bytes",
               "visible_bytes", "tool_bytes", "hidden_tool_bytes")

    def medians(fields, sample):
        return {key: median(r[key] for r in sample) if sample else None for key in fields}

    good = [r for r in rows if r["completed"]]
    return dict(sessions=len(rows), **totals,
                all_median=medians(context, rows), completed_median=medians(timing + context, good))


def compare(rows, left, right):
    pairs = {}
    for row in rows:
        if row["lang"] in (left, right) and row["completed"]:
            pairs.setdefault((row["task"], row["repetition"]), {})[row["lang"]] = row
    matched = [(p[left], p[right]) for p in pairs.values() if len(p) == 2]
    result = {"n": len(matched)}
    for field in ("first_saved_ns", "saved_ns", "elapsed_ns", "tool_ns", "visible_bytes", "sites"):
        differences = [b[field] - a[field] for a, b in matched]
        if matched:
            result[field] = {
                left: median(a[field] for a, _ in matched),
                right: median(b[field] for _, b in matched),
                "right_minus_left": median(differences),
                "left_lower": sum(d > 0 for d in differences),
                "right_lower": sum(d < 0 for d in differences),
            }
    return result


def group(rows, languages):
    return {
        "by_language": {lang: summarize([r for r in rows if r["lang"] == lang])
                        for lang in languages},
        "pairs": {f"{a}/{b}": compare(rows, a, b) for a, b in combinations(languages, 2)},
    }


def report(root: Path):
    records = (root / "attempts.jsonl").read_text().splitlines()
    rows = [metrics(json.loads(line)) for line in records]
    if not rows or len({r["id"] for r in rows}) != len(rows):
        raise ValueError("empty archive or duplicate session id")
    # Keep the historical language key and pair order in old measurements.
    # Reject sessions mixing the pre- and post-rename identifiers.
    primary = "xdl" if any(r["lang"] == "xdl" for r in rows) else "xumi"
    languages = (primary, *OTHER_LANGUAGES)
    slots = set()
    tasks = {}
    for row in rows:
        task, lang = row["task"], row["lang"]
        slot = (task, lang, row["repetition"])
        if slot in slots or lang not in languages or tasks.setdefault(task, row["kind"]) != row["kind"]:
            raise ValueError(f"duplicate or inconsistent assignment: {slot}")
        slots.add(slot)
    for task, _, repetition in slots:
        if any((task, lang, repetition) not in slots for lang in languages):
            raise ValueError(f"missing session record: {task} round {repetition}; keep unanswered rows")

    summary = dict(budget_ns=BUDGET_NS, **group(rows, languages))
    summary["by_task"] = {task: group([r for r in rows if r["task"] == task], languages) for task in sorted(tasks)}
    with (root / "samples.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    (root / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")
    return summary


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    report(parser.parse_args().root)
