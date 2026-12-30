"""Use the original review packets and scorer for three matched, known tasks."""
import argparse
import csv
import json
from pathlib import Path

from ..packets import collect, create, schedule
from ..replay import metrics

JOBS = {j["id"]: j for j in schedule() if j["arm"] == "review"}
ORDER = ("17", "12", "13", "28", "29", "33", "49", "45", "48")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    launch = subs.add_parser("create")
    launch.add_argument("original", type=Path)
    launch.add_argument("revised", type=Path)
    launch.add_argument("work", type=Path)
    finish = subs.add_parser("collect")
    finish.add_argument("work", type=Path)
    finish.add_argument("output", type=Path)
    args = parser.parse_args()
    jobs = [JOBS[k] for k in ORDER]
    if args.action == "create":
        create(args.original, args.work / "a", jobs=jobs)
        create(args.revised, args.work / "b", jobs=jobs)
        return
    rows = []
    for lane, edition in (("a", "original"), ("b", "revised")):
        out = args.output / edition
        collect(args.work / lane, out, jobs=jobs)
        records = (out / "attempts.jsonl").read_text().splitlines()
        for job, record in zip(jobs, records, strict=True):
            raw = json.loads(record)
            assert all(raw[k] == v for k, v in job.items())
            lookups = [e for e in raw["events"] if e["action"] == "explain"]
            rows.append(dict(edition=edition, **metrics(raw), queries=len(lookups),
                             missed=sum(e["tools"][0]["exit"] != 0 for e in lookups)))
    with (args.output / "samples.csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
