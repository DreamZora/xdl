"""Replay three programs in isolated copies, or review the archived run without compilers."""
import argparse
from pathlib import Path

from xumi_tools.coverage import decode, require
from xumi_tools.project import digest, encoded
from ..stage90resident import fingerprint
from .review import PROGRAMS, RESULTS, review


def collect(paths):
    from .run import run
    require({key: digest(path) for key, path in paths.items()} == PROGRAMS, "binary identity")
    shared = None
    checks = {}
    for key, exe in paths.items():
        result = run(exe)
        require(result.pop("program") == PROGRAMS[key], "program changed")
        require(shared is None or shared == result, f"{key} disagrees with RC2")
        checks[key] = fingerprint(result)
        shared = result
    return dict(programs=PROGRAMS, checks=checks, shared=shared)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for label in PROGRAMS:
        parser.add_argument("--" + label, type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    paths = {label: path.resolve(strict=True) for label in PROGRAMS
             if (path := getattr(args, label)) is not None}
    if not paths and not args.out:
        print(review(decode(RESULTS.read_bytes())))
        return
    if paths.keys() != PROGRAMS.keys():
        parser.error("provide all three compilers")
    report = collect(paths)
    counts = review(report)
    if args.out:
        with args.out.open("xb") as output:
            output.write(encoded(report))
    else:
        require(report == decode(RESULTS.read_bytes()), "archive mismatch")
    print(counts)


if __name__ == "__main__":
    main()
