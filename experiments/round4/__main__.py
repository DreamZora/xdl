"""Replay independent first drafts or package one task for a new participant."""
import argparse
from difflib import unified_diff
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import HERE, TASKS, grade, material, prepare


def changes(task, text):
    old = next(iter(material(task).values()))
    edits = list(unified_diff(old.splitlines(), text.splitlines(), n=0))[2:]
    return dict(added=sum(x.startswith("+") for x in edits),
                deleted=sum(x.startswith("-") for x in edits))


def replay(task, path, compiler):
    text = path.read_text()
    with TemporaryDirectory() as work:
        scores = grade(task, text, Path(work)/task, compiler)
    return dict(first_sha256=sha256(path.read_bytes()).hexdigest(), changes=changes(task, text),
                tested=scores, passed=all(item["passed"] for item in scores.values()))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    p.add_argument("--widths", type=Path, default=Path("target/round4/widths/release/xdl"))
    p.add_argument("--task", choices=TASKS)
    p.add_argument("--prepare", type=Path)
    p.add_argument("--answer", type=Path)
    args = p.parse_args()
    if args.prepare or args.answer:
        if not args.task or (args.prepare and args.answer):
            p.error("use --task with either --prepare or --answer")
        if args.prepare:
            prepare(args.task, args.prepare)
            return
    result = {}
    for task in TASKS:
        if args.task and args.task != task:
            continue
        compiler = args.widths if task.startswith("width") else args.compiler
        draft = args.answer or HERE/"answers"/task/Path(next(iter(material(task)))).with_suffix(".xdl")
        result[task] = replay(task, draft, compiler)
    print(json.dumps(result, indent=2))
    if not all(row["passed"] for row in result.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
