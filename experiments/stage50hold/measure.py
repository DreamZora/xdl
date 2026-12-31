"""Measure from source save through first actionable feedback in a fresh process."""
import argparse
from itertools import permutations
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns as now

from ..baselines.runner import check_fault
from ..rtl_map.audit import require
from ..stage6a.oracle import _samples, _check
from ..stage7a.runner import invoke
from ..stage7d.measure import digest
from . import MODES, case, inject, sealed
from .__main__ import setup
from .oracle import WIDTHS


def repair(work, command, design, original, broken, fault):
    file = work / "Ledger.xum"
    start = now()
    file.write_text(broken)
    result = invoke(work, command)
    failure = now() - start
    check_fault(result, command, design, fault)
    start = now()
    file.write_text(original)
    # Stop after the prefix is received but consume and check every sample.
    with subprocess.Popen(command, cwd=work, stdin=subprocess.DEVNULL, env={"PATH": ""},
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
        first = [proc.stdout.readline() for _ in range(3)]
        _samples(design, first)
        repair_ns = now() - start
        lines = first + proc.stdout.readlines()
        require(proc.wait(timeout=20) == 0 and not proc.stderr.read(), "edit failed")
    n = len(design.vectors)
    require(len(lines) == n+1, "partial trace")
    _samples(design, lines[:-1])
    _check(lines[-1], dict(engine="interpreter", samples=n, checked=n, status="ok"), "repair")
    return [failure, repair_ns, now() - start]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--compiler", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    exe = args.compiler.resolve(strict=True)
    sealed()
    design = case(*WIDTHS[-1])
    data = dict(compiler=digest(exe), key=design.key, sources={}, measurements=[])
    order = list(permutations(["ordinary", "repeat", "native"]))
    with TemporaryDirectory(prefix="ledger-edit-") as tmp:
        tests = {}
        for tag in order[0]:
            work = Path(tmp) / tag
            work.mkdir()
            mode = MODES[1] if tag == "native" else MODES[0]
            args_, _, files = setup(work, design, mode, None)
            data["sources"][tag] = files
            broken, fault = inject(design, mode, "gross")
            command = [exe, *args_, "--sim", "vectors.jsonl", "--batch-size", "1"]
            tests[tag] = work, command, design, (work/"Ledger.xum").read_text(), broken, fault
        for i in range(101):
            plan = order[i % len(order)]
            data["measurements"].append([plan, [repair(*tests[tag]) for tag in plan]])
    require(data["compiler"] == digest(exe), "compiler changed")
    with args.out.open("x") as out:
        json.dump(data, out, separators=(",", ":"))
        out.write("\n")


if __name__ == "__main__":
    main()
