"""Freeze a first draft before returning its only public diagnostic."""
import argparse
from pathlib import Path

from . import HERE, TASKS
from .grade import public, receive


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("task", choices=TASKS)
    p.add_argument("packet", type=Path)
    p.add_argument("--candidate", type=Path, required=True)
    p.add_argument("--repair", action="store_true")
    args = p.parse_args()
    root = HERE/"answers"/args.task
    compiler = args.candidate.resolve(strict=True)
    if args.repair and not public(args.task, root/"first", compiler)["exit"]:
        p.error("repair only after failed public compilation")
    output = root/("repair" if args.repair else "first")
    receive(args.task, args.packet, output)
    result = public(args.task, output, compiler)
    print(result["diagnostic"] or "compiled")
    raise SystemExit(result["exit"])


if __name__ == "__main__":
    main()
