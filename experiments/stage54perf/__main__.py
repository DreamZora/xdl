"""Compare new processes and warm V1 edits with identical observations."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
from tempfile import TemporaryDirectory

from xumi_tools.project import digest
from .fixture import LONG, require, sources
from .probe import prepare_lock, project, session

PAIRS = {
    "plain": (("old", "plain"), ("new", "plain")),
    "exact": (("old", "exact"), ("new", "exact")),
    "roots": (("new", "exact"), ("new", "roots")),
    "lock": (("new", "pinned"), ("new", "extension")),
}
ROUNDS = 12


def schedule(number):
    names = list(PAIRS)
    offset = number % len(names)
    for name in names[offset:] + names[:offset]:
        yield name, "ab" if number % 2 == 0 else "ba"


def summarize(rows):
    result = {}
    for group in dict.fromkeys(r["group"] for r in rows):
        series = [row for row in rows if row["group"] == group]
        result[group] = {}
        for key in series[0]["a"]:
            pairs = [(row["a"][key], row["b"][key]) for row in series]
            ratios = [b/a for a, b in pairs]
            ratio = median(ratios)
            mad = median(abs(value-ratio) for value in ratios)
            slower = sum(r > 1 for r in ratios)
            flag = ratio > 1.15 and ratio-1 > 2*mad and slower*6 >= 5*len(series)
            if key == "replay":
                pairs = [(LONG*1e9/a, LONG*1e9/b) for a, b in pairs]
            elif key != "rss":
                pairs = [(a/1000, b/1000) for a, b in pairs]
            a, b = zip(*pairs)
            result[group][key] = dict(a=round(median(a), 2), b=round(median(b), 2),
                                      ratio=round(ratio, 4), mad=round(mad, 4),
                                      slower=slower, inspect=flag)
    return result


def prepare(root, compiler):
    contexts = {}
    for mode in ("plain", "exact", "pinned", "extension"):
        work = root / mode
        work.mkdir()
        leaf = sources(work, mode != "plain")
        if mode in ("pinned", "extension"):
            contexts[mode] = prepare_lock(work, compiler, mode == "extension")
        else:
            contexts[mode] = (work, leaf)
    contexts["roots"] = contexts["exact"]
    return contexts


def host(cpu):
    model = next((line.partition(":")[2].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                  if line.startswith("model name")), platform.machine())
    return dict(cpu=cpu, model=model, python=platform.python_version(), kernel=platform.release(),
                rust=subprocess.check_output(["rustc", "-V"], text=True).strip(),
                start=datetime.now(timezone.utc).isoformat(), load_start=os.getloadavg())


def measure(binaries, cpu, rounds, *, lock_only=False):
    os.sched_setaffinity(0, {cpu})
    info = host(cpu)
    records, proof = [], {}
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        ctx = prepare(root, binaries["new"])
        inputs = {str(p.relative_to(root)): digest(p) for p in sorted(root.rglob("*")) if p.is_file()}
        for number in range(-1, rounds):
            for group, order in schedule(number):
                if lock_only and group != "lock":
                    continue
                data = dict(group=group, round=number, order=order)
                for side in order:
                    version, mode = PAIRS[group][side == "b"]
                    compiler = binaries[version]
                    if group == "lock":
                        cost, witness = project(compiler, ctx[mode])
                    else:
                        cwd, leaf = ctx[mode]
                        cost, witness = session(compiler, cwd, mode, leaf)
                    require(proof.setdefault(group, witness) == witness,
                            f"{group} pair {number} {side}: observable results differ")
                    data[side] = cost
                if number >= 0:
                    records.append(data)
    if not lock_only:
        require(proof["exact"] == proof["roots"], "different binding results")
    info["load_end"] = os.getloadavg()
    info["end"] = datetime.now(timezone.utc).isoformat()
    return dict(host=info, compilers={label: digest(path) for label, path in binaries.items()},
                inputs=inputs, proof=proof, rows=records, summary=summarize(records))


def save(path, result):
    # Keep the raw observations legible, one pair per line.
    body = json.dumps({k: v for k, v in result.items() if k != "rows"}, sort_keys=True, indent=2)
    pairs = ",\n".join("    " + json.dumps(pair, sort_keys=True, separators=(",", ":"))
                       for pair in result["rows"])
    path.write_text(body.removesuffix("\n}") + ',\n  "rows": [\n' + pairs + "\n  ]\n}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--old", type=Path)
    selection.add_argument("--lock-only", action="store_true", help="repeat the paired project API calls only")
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=ROUNDS)
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    args = parser.parse_args()
    require(args.rounds >= 2 and args.rounds % 2 == 0, "use a positive even number of pairs")
    compilers = dict(new=args.candidate.resolve(strict=True))
    if args.old:
        compilers["old"] = args.old.resolve(strict=True)
    result = measure(compilers, args.cpu, args.rounds, lock_only=args.lock_only)
    save(args.out, result)
    print(json.dumps(result["summary"], indent=2))


if __name__ == "__main__":
    main()
