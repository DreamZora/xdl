"""Distribute only one arm, then seal the answer before grading it."""
import argparse
import json
from pathlib import Path
from shutil import copyfile

from .check import ARMS, HERE, SOURCE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=ARMS)
    parser.add_argument("packet", type=Path)
    parser.add_argument("--receive", choices=("first", "repair"))
    args = parser.parse_args()
    folder = args.packet
    task = (HERE / "TASK.txt").read_text() + (HERE / f"{args.arm}.txt").read_text()
    if not args.receive:
        folder.mkdir()
        (folder / "TASK.txt").write_text(task)
        copyfile(HERE / f"{args.arm}.xdl", folder / SOURCE)
        return
    answer = HERE / "answers" / args.arm / args.receive
    files = ("start", "end", SOURCE)
    extra = {p.name for p in folder.iterdir()} - {*files, "TASK.txt"}
    if (folder / "TASK.txt").read_text() != task:
        extra.add("TASK.txt")
    answer.mkdir(parents=True)
    for name in files:
        copyfile(folder / name, answer / name)
    (answer / "extra.json").write_text(json.dumps(sorted(extra)) + "\n")


if __name__ == "__main__":
    main()
