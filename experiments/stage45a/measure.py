"""Alternate ordinary/ordinary/typed controls in the same feature build."""
import argparse
import csv
from itertools import permutations
import json
import math
from pathlib import Path
import re
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..stage7d.edits import launch, finish
from ..stage39c.project import encoded
from . import HERE, require, sources
from .oracle import trace
from .project import verify_sim

ARMS = ("ordinary", "repeat", "typed")
ORDER = list(permutations(ARMS))
ROUNDS = 102
FIELDS = ("kind", "round", "order", "mode", "arm", "ns", "hwm_kib")


def bench(work, compiler, kind):
    rows, _ = trace(255)
    (work/"DualFilter.xum").write_text((HERE/"DualFilter.xum").read_text())
    (work/"rows.jsonl").write_text(encoded(rows))
    normal, typed = sources()
    request = dict(version=1, top="DualFilter.xum", libs=["Qualifier.xum"])
    if kind == "sim":
        request.update(sim="rows.jsonl")
    else:
        request.update(emit=["sv"])
    data = encoded([request]).encode()
    args = [compiler, "--session-v1"]
    warm = {arm: launch(work, args) for arm in ARMS}
    reference = {}
    try:
        # All measured requests follow a change to the leaf, even in a warm session.
        for i in range(-1, ROUNDS):
            for order, arm in enumerate(ORDER[i % len(ORDER)]):
                leaf = typed if arm == "typed" else normal
                if i % 2:
                    leaf = leaf.replace("let different =", "let different  =")
                modes = ("cold", "warm") if (i+order) % 2 else ("warm", "cold")
                for mode in modes:
                    start = perf_counter_ns()
                    (work/"Qualifier.xum").write_text(leaf)
                    proc = warm[arm] if mode == "warm" else launch(work, args)
                    proc.stdin.write(data)
                    proc.stdin.flush()
                    reply = json.loads(proc.stdout.readline())
                    elapsed = perf_counter_ns() - start
                    status = Path(f"/proc/{proc.pid}/status").read_text()
                    peak = int(re.search(r"VmHWM:\s+(\d+) kB", status).group(1))
                    if mode == "cold":
                        finish(proc, 0)
                    require(reply["ok"] and len(reply["rebuilt"]) == 3
                            and not reply["reused"] and not reply["plan_reused"], "stale project")
                    if kind == "sim":
                        verify_sim(reply["trace"], rows, "interpreter")
                    else:
                        output = reply["artifacts"]["sv"]
                        key = arm == "typed", i % 2
                        require(output and reference.setdefault(key, output) == output, "different SV")
                    if i >= 0:
                        yield dict(kind=kind, round=i, order=order, mode=mode, arm=arm,
                                   ns=elapsed, hwm_kib=peak)
    finally:
        for proc in warm.values():
            finish(proc, 0)


def summarize(rows):
    expected = {(kind, i, mode, j, arm)
                for kind in ("sv", "sim") for i in range(ROUNDS)
                for mode in ("cold", "warm")
                for j, arm in enumerate(ORDER[i % len(ORDER)])}
    groups = {}
    for row in rows:
        kind, mode, arm = row["kind"], row["mode"], row["arm"]
        expected.remove((kind, int(row["round"]), mode, int(row["order"]), arm))
        ns, peak = int(row["ns"]), int(row["hwm_kib"])
        require(ns > 0 and peak > 0, "missing measurement")
        groups.setdefault((kind, mode, arm), []).append((ns, peak))
    require(not expected, "incomplete pairs")
    for key, group in sorted(groups.items()):
        times = sorted(ns/1e6 for ns, _ in group)
        p95 = times[math.ceil(.95*len(times))-1]
        print(*key, f"{median(times):.3f}/{p95:.3f} ms", max(p for _, p in group), "KiB")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=Path("target/p45a"))
    parser.add_argument("--summary", action="store_true")
    args = parser.parse_args()
    root = args.base.resolve()
    path = (HERE if args.summary else root)/"samples.csv"
    if not args.summary:
        with TemporaryDirectory(dir=root) as work, path.open("w", newline="") as out:
            writer = csv.DictWriter(out, fieldnames=FIELDS, lineterminator="\n")
            writer.writeheader()
            for kind in ("sv", "sim"):
                writer.writerows(bench(Path(work), root/"experimental-local-types", kind))
    with path.open() as stream:
        summarize(csv.DictReader(stream))


if __name__ == "__main__":
    main()
