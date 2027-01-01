"""Archive the full denominator; resolve each verdict back to the exact text sent."""
import argparse
from collections import Counter
import csv
import gzip
import json
from math import ceil
from pathlib import Path
from random import Random
from statistics import median

from ...evidence_output import new_report, save_report
from ...stage183ai.report import BUDGET_NS, DEADLINES, actions_wait, quantiles, read
from . import protocol, transport

JOB = ("id", "task", "kind", "direction", "arm", "repetition")


def load(path):
    return json.loads(read(path), object_pairs_hook=transport.unique)


def grades(root, identity, prepare):
    batches, receipts = {}, {}
    for path in sorted((root / "runs").glob("*/scores.json")):
        run = int(path.parent.name)
        metadata = load(path.with_name("metadata.json"))
        grade = load(path)
        if any(d[k] != v for k, v in dict(identity, run=run).items() for d in (metadata, grade)):
            raise ValueError(f"wrong run, revision or preflight: {run}")
        remote = metadata["remote"]
        if (remote["head_sha"] != identity["revision"] or remote["id"] != run
                or remote["conclusion"] != "success" or remote["event"] != "workflow_dispatch"
                or any(remote[k] != prepare[k] for k in ("workflow_id", "path", "head_branch"))):
            raise ValueError(f"inconsistent Actions metadata: {run}")
        payload = transport.decode(metadata["payload"], identity["revision"])
        if payload["prepare"] != identity["prepare"]:
            raise ValueError(f"wrong preflight in dispatch: {run}")
        pending = {(j["id"], j["number"]): j["files"] for j in payload["submissions"]}
        for result in grade["results"]:
            protocol.check_score(result)
            pair = result["id"], result["number"]
            key = (run, *pair)
            if pair not in pending or key in receipts:
                raise ValueError(f"unexpected or repeated score: {key}")
            receipts[key] = pending.pop(pair), result
        if pending:
            raise ValueError(f"missing remote grades for {run}: {list(pending)}")
        batches[run] = dict(metadata=metadata, grade=grade)
    return batches, receipts


def session(root, job, identity, batches, receipts, copies):
    folder = root / "records" / job["id"]
    state = {"events": [], "closed": False}
    if folder.is_symlink():
        raise ValueError(f"unexpected session link: {folder}")
    if folder.exists():
        state = load(folder / "events.json")
        if not state["closed"] or any(state[k] != v for k, v in identity.items()):
            raise ValueError(f"unfinished session or wrong identity: {job['id']}")
    row = {**state, **identity, **{k: job[k] for k in JOB}}
    last, number, stopped = 0, 0, False
    for i, event in enumerate(row["events"]):
        if not last <= event["at_ns"] <= event["end_ns"]:
            raise ValueError(f"invalid monotonic timeline: {job['id']}")
        last = event["end_ns"]
        action = event["action"]
        if len(event.get("response", "").encode()) != event["visible"]:
            raise ValueError(f"visible response length differs: {folder}")
        if stopped or (action == "open") != (i == 0):
            raise ValueError(f"invalid open/close sequence: {job['id']}")
        if action == "error":
            stopped = event["error"] in ("timeout", "invalid_draft")
            continue
        if action in ("open", "more"):
            continue
        number += 1
        if action != "submit" or number > 3 or number != event["number"] or event["at_ns"] > BUDGET_NS:
            raise ValueError(f"unexpected event or submission number: {job['id']}")
        draft = folder / str(number)
        files = transport.read_files(draft, job["start"])
        copies[job["id"], number] = files
        result = event["result"]
        if result is None:
            if not event.get("error"):
                raise ValueError("missing transport failure")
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
        stopped = result["public"]["ok"] or number == 3 or last > BUDGET_NS
    if folder.exists() and {p.name for p in folder.iterdir() if p.is_dir()} != {
            str(n) for n in range(1, number + 1)}:
        raise ValueError(f"unmatched saved submissions: {folder}")
    return row


def metrics(row, job, copies, batches):
    events = row["events"]
    drafts = [e for e in events if e["action"] == "submit"]
    first = drafts[0] if drafts else None
    last = drafts[-1] if drafts else None
    first_result = first["result"] if first else None
    final = last["result"] if last else None
    scored = [e["result"] for e in drafts if e["result"] is not None]
    reads = [e for e in events if e["action"] == "more"]
    errors = [e["error"] for e in events if e["action"] == "error"]
    public = bool(final and final["public"]["ok"])
    verified = public and final["independent"]["ok"]
    completed = verified and last["end_ns"] <= BUDGET_NS
    elapsed = last["end_ns"] if completed else None
    files = copies[row["id"], last["number"]] if last else {}
    changed = sorted(n for n, text in files.items() if text != job["start"][n])
    if final and final["changed"] != changed:
        raise ValueError(f"changed file count differs: {row['id']}")
    calls = [t for r in scored for t in r["public"]["tools"]]
    hidden = [t for r in scored for c in r["independent"]["cases"] for t in c["tools"]]
    missed = sorted({f for r in scored if r["public"]["ok"]
                     for c in r["independent"]["cases"] for f in c["failures"]})
    syntax = first_result["public"]["syntax"] if first_result else None
    return dict(
        **{k: row[k] for k in JOB},
        opened=int(bool(events)), attempts=len(drafts), corrections=max(0, len(drafts) - 1),
        first_syntax_known=int(syntax is not None), first_syntax=int(bool(syntax)),
        first_compile=int(bool(first_result and first_result["public"]["compiled"])),
        first_public=int(bool(first_result and first_result["public"]["ok"])),
        first_independent=int(bool(first_result and first_result["independent"]["ok"])),
        first_verified=int(verified and len(drafts) == 1), first_on_time=int(completed and len(drafts) == 1),
        public=int(public), completed=int(completed), false_accept=int(public and not verified),
        missed=json.dumps(missed, ensure_ascii=False),
        public_fail_hidden_pass=sum(not r["public"]["ok"] and r["independent"]["ok"] for r in scored),
        scope_errors=sum(not r["scope"] for r in scored), invalid_drafts=errors.count("invalid_draft"),
        tool_failures=len(drafts) - len(scored), unsubmitted=int(not drafts),
        late=int("timeout" in errors or bool(events and events[-1]["end_ns"] > BUDGET_NS)),
        first_saved_ns=first["at_ns"] if first else None, saved_ns=last["at_ns"] if completed else None,
        receipt_ns=last["end_ns"] if final else None, elapsed_ns=elapsed,
        **{f"within_{d}s": int(completed and elapsed <= d * 10**9) for d in DEADLINES},
        batch_wait_ns=sum(e["dispatch_ns"] - e["at_ns"] for e in drafts if e["dispatch_ns"] is not None),
        remote_wait_ns=sum(e["end_ns"] - e["dispatch_ns"] for e in drafts if e["dispatch_ns"] is not None),
        actions_start_delay_s=actions_wait(drafts, batches),
        queue_ns=sum(r["queue_ns"] for r in scored), public_ns=sum(r["public_ns"] for r in scored),
        oracle_ns=sum(r["oracle_ns"] for r in scored),
        tool_ns=sum(t["wait_ns"] for t in calls), tool_bytes=sum(t["raw"] for t in calls),
        hidden_tool_ns=sum(t["wait_ns"] for t in hidden), hidden_tool_bytes=sum(t["raw"] for t in hidden),
        hunks=final["hunks"] if final else None, changed_files=";".join(changed) if last else None,
        files=len(changed) if last else None,
        initial_bytes=sum(e["visible"] for e in events if e["action"] == "open"),
        more=len(reads), extra_bytes=sum(e["visible"] for e in reads),
        visible_bytes=sum(e["visible"] for e in events),
        source_bytes=sum(e["source"] for e in events), repeated_bytes=sum(e["repeated"] for e in events),
    )


def totals(rows):
    counts = ("opened", "attempts", "corrections", "first_syntax_known", "first_syntax", "first_compile",
              "first_public", "first_independent", "first_verified", "first_on_time", "public", "completed",
              "false_accept", "public_fail_hidden_pass", "scope_errors", "invalid_drafts", "tool_failures",
              "unsubmitted", "late")
    values = {k: sum(r[k] for r in rows) for k in counts}
    deadlines = {d: sum(r[f"within_{d}s"] for r in rows) for d in DEADLINES}
    faults = Counter(f for r in rows for f in json.loads(r["missed"]))
    return dict(sessions=len(rows), **values, within_seconds=deadlines, missed=faults)


def bootstrap(groups):
    # Resample whole tasks. An unmatched task remains an empty group.
    rng = Random(196)
    estimates = []
    for _ in range(10_000):
        sample = [rate for task in rng.choices(groups, k=len(groups)) for rate in task]
        if sample:
            estimates.append(median(sample))
    estimates.sort()
    matched = sum(bool(g) for g in groups)
    ci = [estimates[ceil(p * len(estimates)) - 1] for p in (.025, .975)] if matched >= 2 else None
    return dict(tasks=len(groups), matched_tasks=matched, draws=10_000, nonempty=len(estimates),
                seed=196, median_reduction_ci95=ci)


def summarize(rows):
    sessions = {(r["task"], r["repetition"], r["arm"]): r for r in rows}
    clusters = {}
    pairs = []
    for task in sorted({r["task"] for r in rows}):
        clusters[task] = []
        for repetition in range(1, 4):
            a, b = (sessions[task, repetition, arm] for arm in protocol.ARMS)
            if a["completed"] and b["completed"]:
                pairs.append((a, b))
                clusters[task].append(1 - b["elapsed_ns"] / a["elapsed_ns"])
    by_arm = {arm: totals([r for r in rows if r["arm"] == arm]) for arm in protocol.ARMS}
    comparison = dict(n=len(pairs), assisted_faster=sum(b["elapsed_ns"] < a["elapsed_ns"] for a, b in pairs))
    for k in ("elapsed_ns", "first_saved_ns", "saved_ns", "batch_wait_ns", "remote_wait_ns", "queue_ns",
              "public_ns", "oracle_ns", "tool_ns", "hidden_tool_ns", "tool_bytes", "hidden_tool_bytes",
              "initial_bytes", "more", "extra_bytes", "repeated_bytes", "visible_bytes", "files", "hunks"):
        comparison[k] = dict(explicit=quantiles(a[k] for a, _ in pairs),
                             assisted=quantiles(b[k] for _, b in pairs),
                             assisted_minus_explicit=quantiles(b[k] - a[k] for a, b in pairs))
    comparison["elapsed_reduction"] = quantiles(r for rates in clusters.values() for r in rates)
    if len(clusters) > 1:
        comparison["task_bootstrap"] = bootstrap(list(clusters.values()))
    return dict(by_arm=by_arm, pairs=comparison)


def report(root, out):
    if not (root / "complete").is_file():
        raise ValueError("wait for the host and remote grades to finish")
    raw = read(root / "packets.json")
    manifest = protocol.packets(raw)
    identity = {k: manifest[k] for k in ("revision", "prepare")}
    prepare = load(root / "prepare.json")
    if (prepare["head_sha"] != identity["revision"] or prepare["id"] != identity["prepare"]
            or prepare["conclusion"] != "success" or prepare["event"] != "workflow_dispatch"):
        raise ValueError("wrong Actions preflight")
    jobs = manifest["packets"]
    unexpected = {p.name for p in (root / "records").iterdir()} - {job["id"] for job in jobs}
    if unexpected:
        raise ValueError(f"unexpected session directories: {sorted(unexpected)}")
    batches, receipts = grades(root, identity, prepare)
    copies = {}
    records = [session(root, job, identity, batches, receipts, copies) for job in jobs]
    if receipts:
        raise ValueError(f"unmatched remote scores: {list(receipts)}")
    rows = [metrics(row, job, copies, batches) for row, job in zip(records, jobs, strict=True)]
    summary = dict(**identity, candidate=manifest["candidate"], budget_ns=BUDGET_NS,
                   runs=list(batches), **summarize(rows))
    for field in ("kind", "task", "direction"):
        summary[f"by_{field}"] = {
            value: summarize([r for r in rows if r[field] == value])
            for value in sorted({r[field] for r in rows})
        }
    out.mkdir(parents=True)
    for (key, number), files in copies.items():
        transport.write_files(out / key / str(number), files)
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
