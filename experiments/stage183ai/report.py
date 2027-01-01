"""Seal the 72 host records and summarize delivery, without rerunning any tool."""
import argparse
from collections import Counter
import csv
from datetime import datetime
import gzip
import json
from math import ceil
from pathlib import Path
import random
import re
from statistics import median

from ..evidence_output import new_report, save_report
from .transport import decode, unique


ARMS = ("lean", "context")
KINDS = ("new", "add", "fix", "refactor")
DEADLINES = (5, 10, 15, 900)
BUDGET_NS = DEADLINES[-1] * 10**9
JOB = ("id", "task", "kind", "arm", "repetition")


def read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"expected ordinary file: {path}")
    return path.read_bytes()


def check_assignments(packets):
    """Keep unanswered slots but reject a missing task, arm or repetition."""
    ids, slots, tasks = set(), set(), {}
    for job in packets:
        slot = job["task"], job["arm"], job["repetition"]
        if job["id"] in ids or slot in slots:
            raise ValueError(f"repeated assignment: {slot}")
        ids.add(job["id"])
        slots.add(slot)
        common = {key: job[key] for key in ("kind", "prompt", "start", "inputs", "extra", "public")}
        if tasks.setdefault(job["task"], common) != common:
            raise ValueError(f"different materials for {job['task']}")
        if bool(job["context"]) != (job["arm"] == "context"):
            raise ValueError(f"wrong context arm: {slot}")
        if any(not re.fullmatch(r"[a-z][a-z0-9_]*[.]xum|xumi[.]toml|feedback[.]xumb", f)
               for f in job["start"]):
            raise ValueError(f"unexpected draft name: {slot}")
    counts = Counter(item["kind"] for item in tasks.values())
    if counts != {kind: 3 for kind in KINDS} or ids != {f"{n:03}" for n in range(1, 73)}:
        raise ValueError("expected 72 assignments covering three tasks of each kind")
    if sum(len(task["start"]) >= 2 for task in tasks.values()) < 6:
        raise ValueError("expected at least six multi-file tasks")
    if slots != {(task, arm, r) for task in tasks for arm in ARMS for r in range(1, 4)}:
        raise ValueError("incomplete pairing")


def grade_records(root, identity):
    """Join the exact submitted text and remote checks by run, packet and attempt."""
    receipts, batches = {}, {}
    for path in sorted((root / "runs").glob("*/scores.json")):
        run = int(path.parent.name)
        key = {**identity, "run": run}
        metadata = json.loads(read(path.with_name("metadata.json")), object_pairs_hook=unique)
        grade = json.loads(read(path), object_pairs_hook=unique)
        if any(data[k] != v for data in (metadata, grade) for k, v in key.items()):
            raise ValueError(f"wrong run, revision or preflight: {run}")
        payload = decode(metadata["payload"], identity["revision"])
        if payload["prepare"] != identity["prepare"]:
            raise ValueError(f"wrong preflight in dispatch: {run}")
        jobs = {(j["id"], j["number"]): j["files"] for j in payload["submissions"]}
        for result in grade["results"]:
            pair = result["id"], result["number"]
            slot = (run, *pair)
            if pair not in jobs or slot in receipts:
                raise ValueError(f"unexpected or repeated score: {slot}")
            receipts[slot] = (jobs.pop(pair), result)
        if jobs:
            raise ValueError(f"missing remote grades for {run}: {list(jobs)}")
        remote = metadata["remote"]
        if remote["head_sha"] != identity["revision"] or remote["id"] != run or remote["conclusion"] != "success":
            raise ValueError(f"inconsistent Actions metadata: {run}")
        batches[run] = {"metadata": metadata, "grade": grade}
    return receipts, batches


def session(root, job, identity, receipts, batches, copies):
    folder = root / "records" / job["id"]
    if folder.is_symlink():
        raise ValueError(f"expected ordinary directory: {folder}")
    if folder.exists():
        state = json.loads(read(folder / "events.json"), object_pairs_hook=unique)
        if not state["closed"] or any(state[k] != v for k, v in identity.items()):
            raise ValueError(f"unfinished session or wrong identity: {job['id']}")
    else:
        state = {"events": [], "closed": False}
    row = {**state, **identity, **{k: job[k] for k in JOB}}
    last, number, stopped = 0, 0, False
    for i, event in enumerate(row["events"]):
        if not last <= event["at_ns"] <= event["end_ns"]:
            raise ValueError(f"invalid monotonic timeline: {job['id']}")
        last = event["end_ns"]
        if stopped or (event["action"] == "open") != (i == 0):
            raise ValueError(f"invalid open/close sequence: {job['id']}")
        if event["action"] == "error":
            stopped = event["error"] in ("timeout", "invalid_draft")
            continue
        if event["action"] != "submit":
            continue
        number += 1
        if number > 3 or number != event["number"] or event["at_ns"] > BUDGET_NS:
            raise ValueError(f"invalid submission number: {job['id']}")
        draft = folder / str(number)
        if draft.is_symlink() or {p.name for p in draft.iterdir()} != set(job["start"]):
            raise ValueError(f"unexpected or missing source in {draft}")
        files = {name: read(draft / name).decode() for name in job["start"]}
        copies[job["id"], number] = files
        result = event["result"]
        if result is None:
            # A failed remote batch has no verdict and is not a design error.
            stopped = True
            continue
        if receipts.pop((event["run"], job["id"], number), None) != (files, result):
            raise ValueError(f"wrong draft or substituted verdict: {draft}")
        batch = batches[event["run"]]["metadata"]
        dispatch = batch["dispatch_ns"] - state["start_ns"]
        watched = batch["watch_ns"] - state["start_ns"]
        received = batch["received_ns"] - state["start_ns"]
        if ((dispatch, watched) != (event["dispatch_ns"], event["watched_ns"])
                or not event["at_ns"] <= dispatch <= watched <= received <= last):
            raise ValueError(f"invalid remote timeline: {draft}")
        for stage in ("public", "independent"):
            if result[stage]["ok"] and not (result["scope"] and result[stage]["compiled"]):
                raise ValueError(f"inconsistent {stage} verdict: {draft}")
        stopped = result["public"]["ok"] or number == 3
    if folder.exists() and {p.name for p in folder.iterdir() if p.is_dir()} != {
            str(n) for n in range(1, number + 1)}:
        raise ValueError(f"unmatched saved submissions: {folder}")
    return row


def actions_wait(drafts, batches):
    # API timestamps are coarser than the host clock. This is the interval
    # from remote creation to remote start, not pure runner queue occupancy.
    if not drafts:
        return None
    total = 0
    for event in drafts:
        if event["result"] is None:
            return None
        remote = batches[event["run"]]["metadata"]["remote"]
        if not remote["run_started_at"]:
            return None
        total += (datetime.fromisoformat(remote["run_started_at"]) -
                  datetime.fromisoformat(remote["created_at"])).total_seconds()
    return total


def metrics(row, job, copies, batches):
    events = row["events"]
    drafts = [e for e in events if e["action"] == "submit"]
    first = drafts[0] if drafts else None
    last = drafts[-1] if drafts else None
    first_result = first["result"] if first else None
    final = last["result"] if last else None
    scored = [e["result"] for e in drafts if e["result"] is not None]
    reads = [e for e in events if e["action"] in ("more", "explain")]
    errors = [e["error"] for e in events if e["action"] == "error"]
    public = bool(final and final["public"]["ok"])
    verified = public and final["independent"]["ok"]
    completed = verified and last["end_ns"] <= BUDGET_NS
    elapsed = last["end_ns"] if completed else None
    files = copies[row["id"], last["number"]] if last else {}
    changed = sorted(n for n, text in files.items() if text != job["start"][n])
    calls = [t for r in scored for t in r["public"]["tools"]]
    hidden = [t for r in scored for t in r["independent"]["tools"]]
    return dict(
        **{k: row[k] for k in JOB},
        opened=int(any(e["action"] == "open" for e in events)),
        attempts=len(drafts), corrections=max(0, len(drafts) - 1),
        first_elaboration=int(bool(first_result and first_result["public"]["cases"]
                                    and first_result["public"]["cases"][0]["elaborated"])),
        first_compile=int(bool(first_result and first_result["public"]["compiled"])),
        first_public=int(bool(first_result and first_result["public"]["ok"])),
        first_verified=int(completed and len(drafts) == 1),
        public=int(public), completed=int(completed),
        false_accept=int(public and not verified),
        public_fail_hidden_pass=sum(not r["public"]["ok"] and r["independent"]["ok"] for r in scored),
        scope_errors=sum(not r["scope"] for r in scored),
        invalid_drafts=errors.count("invalid_draft"), tool_failures=len(drafts) - len(scored),
        unsubmitted=int(not drafts),
        late=int("timeout" in errors or bool(last and last["end_ns"] > BUDGET_NS)),
        first_saved_ns=first["at_ns"] if first else None,
        saved_ns=last["at_ns"] if completed else None,
        receipt_ns=last["end_ns"] if final else None, elapsed_ns=elapsed,
        **{f"within_{d}s": int(completed and elapsed <= d * 10**9) for d in DEADLINES},
        batch_wait_ns=sum(e["dispatch_ns"] - e["at_ns"] for e in drafts if e["dispatch_ns"] is not None),
        remote_wait_ns=sum(e["end_ns"] - e["dispatch_ns"] for e in drafts if e["dispatch_ns"] is not None),
        actions_start_delay_s=actions_wait(drafts, batches),
        queue_ns=sum(r["queue_ns"] for r in scored),
        public_ns=sum(r["public_ns"] for r in scored),
        oracle_ns=sum(r["oracle_ns"] for r in scored),
        tool_ns=sum(t["wait_ns"] for t in calls), tool_bytes=sum(t["raw"] for t in calls),
        hidden_tool_ns=sum(t["wait_ns"] for t in hidden), hidden_tool_bytes=sum(t["raw"] for t in hidden),
        changed=";".join(final["changed"]) if final else None,
        sites=len(final["changed"]) if final else None, hunks=final["hunks"] if final else None,
        changed_files=";".join(changed) if last else None, files=len(changed) if last else None,
        initial_bytes=sum(e["visible"] for e in events if e["action"] == "open"),
        more=len(reads), extra_bytes=sum(e["visible"] for e in reads),
        visible_bytes=sum(e["visible"] for e in events),
        source_bytes=sum(e["source"] for e in events), repeated_bytes=sum(e["repeated"] for e in events),
    )


def quantiles(values):
    ordered = sorted(values)
    if not ordered:
        return {"p50": None, "p95": None}
    return {"p50": median(ordered), "p95": ordered[ceil(.95 * len(ordered)) - 1]}


def arm_summary(rows):
    counts = ("opened", "attempts", "corrections", "first_elaboration", "first_compile", "first_public",
              "first_verified", "public", "completed", "false_accept", "public_fail_hidden_pass",
              "scope_errors", "invalid_drafts", "tool_failures", "unsubmitted", "late")
    totals = {field: sum(r[field] for r in rows) for field in counts}
    deadlines = {d: sum(r[f"within_{d}s"] for r in rows) for d in DEADLINES}
    return dict(sessions=len(rows), **totals, within_seconds=deadlines)


def bootstrap(groups):
    """Resample whole tasks, not independent copies of each repeated answer."""
    rng = random.Random(183)
    k = len(groups)
    estimates = []
    for _ in range(10_000):
        sample = [rate for task in rng.choices(groups, k=k) for rate in task]
        if sample:
            estimates.append(median(sample))
    estimates.sort()
    return dict(tasks=k, matched_tasks=sum(bool(g) for g in groups),
                draws=10_000, nonempty=len(estimates), seed=183,
                median_reduction_ci95=(
                    [estimates[ceil(p * len(estimates)) - 1] for p in (.025, .975)]
                    if sum(bool(g) for g in groups) >= 2 else None))


def summarize(rows):
    sessions = {(r["task"], r["repetition"], r["arm"]): r for r in rows}
    clusters = {}
    pairs = []
    for task in sorted({r["task"] for r in rows}):
        clusters[task] = []
        for repetition in range(1, 4):
            a, b = (sessions[task, repetition, arm] for arm in ARMS)
            if a["completed"] and b["completed"]:
                pairs.append((a, b))
                clusters[task].append(1 - b["elapsed_ns"] / a["elapsed_ns"])

    by_arm = {arm: arm_summary([r for r in rows if r["arm"] == arm]) for arm in ARMS}
    comparison = dict(n=len(pairs), context_faster=sum(b["elapsed_ns"] < a["elapsed_ns"] for a, b in pairs))
    for field in ("elapsed_ns", "first_saved_ns", "saved_ns", "batch_wait_ns", "remote_wait_ns",
                  "queue_ns", "public_ns", "oracle_ns", "tool_ns", "hidden_tool_ns", "tool_bytes",
                  "hidden_tool_bytes", "initial_bytes", "more", "extra_bytes", "repeated_bytes",
                  "visible_bytes", "files", "sites", "hunks"):
        comparison[field] = dict(lean=quantiles(a[field] for a, _ in pairs),
                                 context=quantiles(b[field] for _, b in pairs),
                                 context_minus_lean=quantiles(b[field] - a[field] for a, b in pairs))
    comparison["elapsed_reduction"] = quantiles(r for rates in clusters.values() for r in rates)
    if len(clusters) > 1:
        comparison["task_bootstrap"] = bootstrap(list(clusters.values()))
    return dict(by_arm=by_arm, pairs=comparison)


def report(root, out):
    if not (root / "complete").is_file():
        raise ValueError("wait for the host and all remote grades to finish")
    raw = read(root / "packets.json")
    manifest = json.loads(raw, object_pairs_hook=unique)
    identity = {k: manifest[k] for k in ("revision", "prepare")}
    prepare = json.loads(read(root / "prepare.json"), object_pairs_hook=unique)
    if (prepare["head_sha"] != identity["revision"] or prepare["id"] != identity["prepare"]
            or prepare["conclusion"] != "success"):
        raise ValueError("wrong Actions preflight")
    jobs = manifest["packets"]
    check_assignments(jobs)
    unexpected = {p.name for p in (root / "records").iterdir()} - {job["id"] for job in jobs}
    if unexpected:
        raise ValueError(f"unexpected session directories: {sorted(unexpected)}")

    copies = {}
    receipts, batches = grade_records(root, identity)
    records = [session(root, job, identity, receipts, batches, copies) for job in jobs]
    if receipts:
        raise ValueError(f"unmatched remote scores: {list(receipts)}")
    rows = [metrics(row, job, copies, batches) for row, job in zip(records, jobs, strict=True)]
    summary = dict(**identity, budget_ns=BUDGET_NS, runs=list(batches), **summarize(rows))
    for field in ("kind", "task"):
        summary[f"by_{field}"] = {
            value: summarize([r for r in rows if r[field] == value])
            for value in sorted({r[field] for r in rows})
        }

    out.mkdir(parents=True)
    for (key, number), files in copies.items():
        dest = out / key / str(number)
        dest.mkdir(parents=True)
        for name, content in files.items():
            with (dest / name).open("xb") as file:
                file.write(content.encode())
    save_report(out / "prepare.json", json.dumps(prepare, indent=2) + "\n")
    with (out / "packets.json.gz").open("xb") as file:
        file.write(gzip.compress(raw, mtime=0))
    for name, items in (("attempts", records), ("runs", batches.values())):
        save_report(out / f"{name}.jsonl", "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in items))
    with (out / "samples.csv").open("x", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    save_report(out / "summary.json", json.dumps(summary, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=new_report)
    args = parser.parse_args()
    report(args.root, args.out)
