"""Prepare matched packets or seal immutable answers. Never copy hidden tests to a packet."""
from argparse import ArgumentParser
from pathlib import Path
import json
import random
import shutil

HERE = Path(__file__).resolve().parent
DOMAINS = ("control", "fabric", "compute")
TASKS = ("feature", "fix", "refactor")
PUBLIC = ("task.md", "review.json", "wiring.json", "public.jsonl")


def schedule():
    rng = random.Random(165)
    number = 0
    for repetition in range(1, 4):
        pairs = [(domain, task) for domain in DOMAINS for task in TASKS]
        rng.shuffle(pairs)
        for group, (domain, task) in enumerate(pairs):
            arms = ["plain", "review"]
            if (repetition + group) % 2:
                arms.reverse()
            for arm in arms:
                number += 1
                yield dict(id=f"{number:02}", domain=domain, task=task, arm=arm, repetition=repetition)


def prepare(project, task, work):
    source = project / task
    spec = json.loads((source / "case.json").read_text())
    start = work / "origin"
    start.mkdir()
    for layer in (project / "project", source / "start"):
        for path in layer.glob("*.xdl"):
            shutil.copyfile(path, start / path.name)
    for name in PUBLIC:
        shutil.copyfile(source / name, work / name)
    shutil.copytree(start, work / "draft")
    return spec


def create(compiler, target, *, jobs=None):
    target.mkdir(parents=True)
    for job in schedule() if jobs is None else jobs:
        folder = target / job["id"]
        folder.mkdir()
        spec = prepare(HERE / job["domain"], job["task"], folder)
        spec.update(compiler=str(compiler.resolve(strict=True)), arm=job["arm"],
                    collector=str(target.resolve() / "notify"))
        (folder / "assignment.json").write_text(json.dumps(spec))
        shutil.copyfile(HERE / "trial.py", folder / "trial.py")


def collect(source, target, *, jobs=None, project=None):
    target.mkdir(parents=True)
    records = []
    scores = {}
    for line in (source / "independent.jsonl").read_text().splitlines():
        score = json.loads(line)
        key = (score.pop("id"), score.pop("number"))
        if key in scores:
            raise ValueError(f"duplicate score: {key}")
        scores[key] = score
    for job in schedule() if jobs is None else jobs:
        base = HERE / job["domain"] if project is None else project(job["domain"])
        directory = base / job["task"]
        folder = source / job["id"]
        for name in PUBLIC:
            if (directory / name).read_bytes() != (folder / name).read_bytes():
                raise ValueError(f"altered public material: {job['id']}/{name}")
        for path in (directory.parent / "project").glob("*.xdl"):
            start = directory / "start" / path.name
            if (folder / "origin" / path.name).read_bytes() != (start if start.exists() else path).read_bytes():
                raise ValueError(f"altered original: {job['id']}/{path.name}")
        state = folder / "attempts.json"
        if not state.exists():
            records.append(dict(job, events=[], closed=False))
            continue
        attempt = json.loads(state.read_text())
        attempt.pop("start_ns")
        spec = json.loads((directory / "case.json").read_text())
        for event in attempt["events"]:
            if event["action"] != "submit":
                continue
            event["independent"] = scores.pop((job["id"], event["number"]))
            subdir = target / job["id"] / str(event["number"])
            subdir.mkdir(parents=True)
            for edit in spec["edit"]:
                shutil.copyfile(folder / str(event["number"]) / edit, subdir / edit)
        records.append(dict(job, **attempt))
    if scores:
        raise ValueError(f"unmatched scores: {scores.keys()}")
    (target / "attempts.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in records))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    fresh = commands.add_parser("create")
    fresh.add_argument("compiler", type=Path)
    fresh.add_argument("target", type=Path)
    seal = commands.add_parser("collect")
    seal.add_argument("source", type=Path)
    seal.add_argument("target", type=Path)
    args = parser.parse_args()
    if args.action == "create":
        create(args.compiler, args.target)
    else:
        collect(args.source, args.target)
