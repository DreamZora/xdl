"""Verify saved drafts against both public workflows and the independent system checks."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import csv
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from experiments.holdout import archived
from experiments.stage72 import require
from .judge import verify
from .packets import HERE, prepare, schedule
from .trial import Trial


@contextmanager
def packet(directory):
    old = Path.cwd()
    try:
        os.chdir(directory)
        yield
    finally:
        os.chdir(old)


def submissions(records):
    for row, assignment in zip(records, schedule(), strict=True):
        require(all(row[k] == v for k, v in assignment.items()), assignment)
        drafts = [e for e in row["events"] if e["action"] == "submit"]
        require(len(drafts) <= 3 and not any(e["passed"] for e in drafts[:-1]), row["id"])
        for i, event in enumerate(drafts, 1):
            check = event["independent"]
            require(event["number"] == i and event["at_ns"] <= event["end_ns"]
                    <= check["received_ns"] <= check["begin_ns"] <= check["end_ns"], row["id"])
            yield row, event


def public(exe, domain, task, archive, expected):
    with TemporaryDirectory() as directory:
        work = Path(directory)
        spec = prepare(HERE / domain, task, work)
        require(sorted(x.name for x in archive.iterdir()) == sorted(spec["edit"]), archive)
        for name in spec["edit"]:
            shutil.copyfile(archive / name, work / "draft" / name)
        with packet(work):
            trial = Trial(dict(spec, arm="review", compiler=exe), json.loads(Path("review.json").read_text()))
            trial.opening()
            for method in (trial.ordinary, trial.assisted):
                passed, details = method()
                require(passed == expected, (archive, method.__name__, details))


def replay(exe, records, root, *, orc, hardware):
    distinct = {}
    for row, event in submissions(records):
        source = root / row["id"] / str(event["number"])
        domain, task = row["domain"], row["task"]
        public(exe, domain, task, source, event["passed"])
        check = event["independent"]
        # Equal bytes on the same task imply equal complete source trees.
        files = tuple((p.name, p.read_bytes()) for p in sorted(source.iterdir()))
        key = domain, task, files
        distinct.setdefault(key, []).append((source, event["passed"], check))

    def verify_one(item):
        (domain, task, _), cases = item
        source, accepted, check = cases[0]
        result = verify(exe, domain, task, source, orc=orc, hardware=hardware and accepted and check["ok"])
        for directory, passed, scored in cases:
            require(passed == accepted and all(result[k] == scored[k] for k in ("compiled", "ok")),
                    (directory, result, scored))
        return dict(domain=domain, task=task, public=accepted,
                    answers=[str(d.relative_to(root)) for d, _, _ in cases], **result)

    # Each hardware replay already launches four external checks in parallel.
    with ThreadPoolExecutor(2) as pool:
        return list(pool.map(verify_one, distinct.items()))


def metrics(row):
    events = row["events"]
    drafts = [e for e in events if e["action"] == "submit"]
    first = drafts[0] if drafts else None
    success = next((e for e in drafts if e["passed"] and e["independent"]["ok"]), None)
    last = drafts[-1] if drafts else None
    tools = [tool for e in events for tool in e["tools"]]
    return dict(id=row["id"], domain=row["domain"], task=row["task"], repetition=row["repetition"],
                arm=row["arm"], attempts=len(drafts),
                first_compile=int(bool(first and first["independent"]["compiled"])),
                first_public=int(bool(first and first["passed"])),
                first_verified=int(bool(success and success is first)),
                completed=int(bool(success and success["independent"]["end_ns"] <= 900_000_000_000)),
                false_accept=int(bool(last and last["passed"] and not last["independent"]["ok"])),
                elapsed_ns=success["independent"]["end_ns"] if success else None,
                first_saved_ns=first["at_ns"] if first else None,
                public_ns=last["end_ns"] if last else None,
                oracle_ns=last["independent"]["end_ns"] - last["independent"]["begin_ns"] if last else None,
                tool_ns=sum(t["wait_ns"] for t in tools), tool_bytes=sum(t["raw"] for t in tools),
                initial_bytes=events[0]["visible"] if events else 0,
                more=sum(e["action"] in ("more", "explain") for e in events),
                extra_bytes=sum(e["visible"] for e in events if e["action"] in ("more", "explain")),
                source_bytes=sum(e.get("source", 0) for e in events),
                repeated_bytes=sum(e.get("repeated", 0) for e in events),
                visible_bytes=sum(e["visible"] for e in events))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--static-orc", action="store_true")
    parser.add_argument("--hardware", action="store_true")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--samples", type=Path)
    args = parser.parse_args()
    with archived(HERE / "answers") as answers:
        records = [json.loads(row) for row in (answers / "attempts.jsonl").read_text().splitlines()]
        result = replay(args.compiler.resolve(strict=True), records, answers,
                        orc=args.static_orc, hardware=args.hardware)
    print(f"{sum(len(x['answers']) for x in result)} drafts, {len(result)} distinct source trees.")
    if args.samples:
        with args.samples.open("w", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(metrics(records[0])), lineterminator="\n")
            writer.writeheader()
            writer.writerows(map(metrics, records))
    if args.report:
        args.report.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
