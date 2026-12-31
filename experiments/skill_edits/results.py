"""Recompute time to independently verified delivery from the frozen sessions."""
import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
from statistics import median

from experiments.stage72 import require
from experiments.holdout import recorded
from experiments.stage165.replay import metrics
from .study import HERE, assignments

ARMS = ("plain", "full", "lean")


def csv_table(file, rows):
    with file.open("w", newline="") as target:
        writer = csv.DictWriter(target, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def measured(row, followup):
    events = row["events"]
    drafts = [event for event in events if event["action"] == "submit"]
    require(len(drafts) <= 3 and not any(e["passed"] for e in drafts[:-1]), row["id"])
    for i, attempt in enumerate(drafts, 1):
        check = attempt["independent"]
        require(attempt["number"] == i and attempt["at_ns"] <= attempt["end_ns"]
                <= check["received_ns"] <= check["begin_ns"] <= check["end_ns"], row["id"])
    opens = [e for e in events if e["action"] == "open"]
    if events:
        require(len(opens) == 1 and opens[0] == events[0], row["id"])
    size = sum(e.get("skill_bytes", 0) for e in opens)
    expected = {"plain": 0, "full": 4624, "lean": 1931 if followup else 1841}
    require(not opens or size == expected[row["arm"]], row["id"])
    reads = [e for e in events if e["action"] == "read"]
    require(not reads or size, row["id"])
    lookups = [e for e in events if e["action"] == "explain"]
    supplements = [e for e in events if e["action"] == "more"]
    counts = metrics(row)
    # Stage 165 did not have a skill reader. Keep its original fields intact.
    return dict(kind=row["kind"], **counts, skill_bytes=size,
                revisions=max(0, len(drafts)-1), skill_reads=len(reads),
                skill_read_bytes=sum(e["visible"] for e in reads),
                explain=len(lookups), unavailable=sum(e["tools"][0]["exit"] != 0 for e in lookups),
                more_files=len(supplements), all_extra=counts["more"] + len(reads),
                false_reject=sum(not d["passed"] and d["independent"]["ok"] for d in drafts))


def records(followup=False):
    folder = "followup" if followup else "answers"
    data = recorded(HERE / folder / "attempts.jsonl").splitlines()
    groups = defaultdict(dict)
    for raw, job in zip(data, assignments(followup), strict=True):
        row = json.loads(raw)
        require(all(row[k] == v for k, v in job.items()), job)
        groups[row["domain"], row["task"], row["repetition"]][row["arm"]] = measured(row, followup)
    for key, group in groups.items():
        require(set(group) == set(ARMS), key)
        common = {r["initial_bytes"] - r["skill_bytes"] - (2 if r["skill_bytes"] else 0)
                  for r in group.values() if r["initial_bytes"]}
        require(len(common) <= 1, ("unequal first screen", key))
    return groups


def summarize(label, groups):
    result = {"group": label, "tasks": len({k[:2] for k in groups}), "triples": len(groups)}
    for arm in ARMS:
        rows = [g[arm] for g in groups.values()]
        times = [r["elapsed_ns"] for r in rows if r["completed"]]
        result[f"{arm}_seconds"] = round(median(times) / 1e9, 4) if times else None
        for key in ("first_verified", "completed", "revisions", "false_accept", "false_reject",
                    "visible_bytes", "all_extra", "skill_reads", "more_files", "explain", "unavailable"):
            result[f"{arm}_{key}"] = sum(r[key] for r in rows)
    for prior in ("plain", "full"):
        pairs = [(g["lean"]["elapsed_ns"], g[prior]["elapsed_ns"]) for g in groups.values()
                 if g["lean"]["completed"] and g[prior]["completed"]]
        diff = [a - b for a, b in pairs]
        result[f"vs_{prior}_pairs"] = len(pairs)
        result[f"vs_{prior}_faster"] = sum(n < 0 for n in diff)
        result[f"vs_{prior}_seconds"] = round(median(diff) / 1e9, 4) if pairs else None
        result[f"vs_{prior}_percent"] = round(median(100 * (a / b - 1) for a, b in pairs), 2) if pairs else None
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--followup", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    groups = records(args.followup)
    rows = [r for group in groups.values() for r in group.values()]
    csv_table(args.out / "samples.csv", rows)
    sections = defaultdict(dict)
    for key, group in groups.items():
        sections["all"][key] = group
        sections[group["plain"]["kind"]][key] = group
        sections["/".join(key[:2])][key] = group
    csv_table(args.out / "results.csv", [summarize(k, v) for k, v in sections.items()])


if __name__ == "__main__":
    main()
