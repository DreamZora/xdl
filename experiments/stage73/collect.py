"""Capture an immutable first draft before any possible repair or hidden grading."""
import argparse
from difflib import unified_diff
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from time import perf_counter_ns, time_ns

from xumi_tools.coverage import require
from xumi_tools.project.manifest import digest
from . import HERE, TOP, packet, public


def changes(case, folder):
    original = HERE/case
    stats = {}
    for p in sorted(original.glob("*.xum*")):
        before, after = p.read_text().splitlines(), (folder/p.name).read_text().splitlines()
        diff = list(unified_diff(before, after))[2:]
        if diff:
            stats[p.name] = {op: sum(line.startswith(op) for line in diff) for op in ("+", "-")}
    return stats


def collect(compiler, case, source, dest, start, finish, *, repair=False):
    limit = 120 if repair else 300
    require(0 < start <= finish <= time_ns(), "invalid times")
    dest.mkdir(parents=True)
    with TemporaryDirectory() as root:
        packet(case, Path(root))
        fresh = Path(root)/case
        error = None
        if (any(p.is_symlink() or not p.is_file() for p in source.iterdir())
                or {p.name for p in source.iterdir()} != {p.name for p in fresh.iterdir()}
                or (source/"TASK.md").read_bytes() != (fresh/"TASK.md").read_bytes()):
            error = "unexpected files or task changes"
    for src in source.glob("*.xum*"):
        require(src.is_file() and not src.is_symlink(), "invalid source")
        shutil.copyfile(src, dest/src.name)
    t = perf_counter_ns()
    if not error:
        error = public(compiler, case, source)
    record = dict(case=case, repair=repair, started=start, finished=finish,
                  elapsed_ns=finish-start, timeout=finish-start>limit*10**9,
                  public_ns=perf_counter_ns()-t, diagnostic=error, compiler=digest(compiler),
                  changes=changes(case, dest))
    (dest/"capture.json").write_text(json.dumps(record, indent=2, sort_keys=True)+"\n")
    print(record)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--packets", type=Path, required=True)
    cli.add_argument("--case", choices=TOP, required=True)
    cli.add_argument("--start", type=int, required=True)
    cli.add_argument("--end", type=int, required=True)
    cli.add_argument("--repair", action="store_true")
    args = cli.parse_args()
    dest = HERE/"answers"/args.case/("repair" if args.repair else "first")
    collect(args.compiler.resolve(strict=True), args.case, args.packets/args.case, dest,
            args.start, args.end, repair=args.repair)


if __name__ == "__main__":
    main()
