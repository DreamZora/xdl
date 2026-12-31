"""Sample the uninstrumented design and mutations using only input vectors."""
import argparse
import json
from pathlib import Path
import platform
import re
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from types import SimpleNamespace

from ...baselines.runner import project
from ...example_history import ROOT
from ...stage5.runner import edit
from ...stage6a.oracle import _check, _unique_object, vectors_text
from ...stage7a.runner import invoke, success
from ...stage7d.measure import digest
from .cases import CASES, monitor
from .properties import Difference

IRQ_FAULTS = {
    "withdraw": ("IrqCore32.xdl", "boundary = at_fetch & !held_fetch", "boundary = at_fetch",
                 (240, "before", "req_valid", 1, 0)),
    "swap": ("IrqCore32.xdl", "drive mcause = csr.mcause\n        drive mtval = csr.mtval",
             "drive mcause = csr.mtval\n        drive mtval = csr.mcause",
             (37, "after", "mcause", 0x8000000b, 0)),
    "offset": ("IrqCore32.xdl", "fetch_wait ? ip : alu.y", "fetch_wait ? ip : (alu.y & 4294967292)",
               (474, "after", "mtval", 7, 4)),
    "overlap": ("IrqCore32.xdl", "drive retire = wb", "drive retire = wb | entering",
                (37, "before", "retire", 0, 1)),
}


def replay(work, command, rows, engine):
    (work / "vectors.jsonl").write_text(vectors_text(SimpleNamespace(vectors=rows), checks=False))
    raw = success(invoke(work, command, "--sim", "vectors.jsonl", "--engine", engine,
                         "--batch-size", "64", timeout=45))
    *lines, summary = raw.splitlines()
    _check(summary, dict(samples=len(rows), checked=0, engine=engine, status="ok"), engine)
    samples = []
    for i, ((pins, _, _), line) in enumerate(zip(rows, lines, strict=True), 1):
        value = json.loads(line, object_pairs_hook=_unique_object)
        if value["sample"] != i or (value["before"] is None) != (i == 1):
            raise ValueError(f"invalid trace at sample {i}")
        samples.append((pins, value["after"], value["before"]))
    return samples


def location(path, pattern):
    """The fixture has exactly one driver and one edit site per observed output."""
    (match,) = re.finditer(pattern, path.read_text())
    text, start = match.string, match.start()
    line = 1 + text.count("\n", 0, start)
    col = start - text.rfind("\n", 0, start)
    end = match.end()
    return dict(file=path.name, start=[line, col],
                end=[1 + text.count("\n", 0, end), end - text.rfind("\n", 0, end)])


def run(name, spec, binary, engine, rounds):
    rows, _ = spec.suite()
    with TemporaryDirectory() as folder:
        work = Path(folder)
        command = project(work, binary, spec, source_root=ROOT)
        observed = replay(work, command, rows, engine)
        counts = monitor(name, observed, rows)
        # Keep the independent full-pin check. Inactive payloads may be unobserved.
        for i, ((_, post, pre), (_, expected, old)) in enumerate(zip(observed, rows, strict=True), 1):
            if post != expected or (i > 1 and pre != old):
                raise ValueError(f"full-pin discrepancy at sample {i}")
        timing = []
        for _ in range(rounds):
            start = perf_counter_ns()
            monitor(name, observed, rows)
            timing.append(perf_counter_ns() - start)
        faults = {}
        for key, (file, old, new, expected) in (IRQ_FAULTS if name == "irq" else spec.FAULTS).items():
            path = work / file
            text = path.read_text()
            edit_site = location(path, re.escape(old))
            path.write_text(edit(text, old, new))
            mutated = replay(work, command, rows, engine)
            path.write_text(text)
            try:
                monitor(name, mutated, rows)
            except Difference as error:
                if error.key != expected:
                    raise
                output = location(work / command[1], rf"\bdrive +{expected[2]}\b")
                faults[key] = dict(first=error.key, rule=error.rule, output=output, edit=edit_site)
            else:
                raise ValueError(f"undetected mutation {key}")
    return dict(samples=len(rows), counts=counts, faults=faults, monitor_ns=timing)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--rounds", type=int, default=0)
    args = parser.parse_args()
    if args.rounds < 0:
        parser.error("rounds must be nonnegative")
    binary = args.compiler.resolve(strict=True)
    compilers = {"interpreter": digest(binary)}
    designs = {name: run(name, spec, binary, "interpreter", args.rounds)
               for name, spec in CASES.items()}
    samples = {name: case.pop("monitor_ns") for name, case in designs.items()}
    if args.orc:
        orc = args.orc.resolve(strict=True)
        compilers["orc"] = digest(orc)
        for name, spec in CASES.items():
            observed = run(name, spec, orc, "orc", 0)
            del observed["monitor_ns"]
            if observed != designs[name]:
                raise ValueError(f"{name}: engine discrepancy")
    print(json.dumps(dict(python=platform.python_version(), compilers=compilers,
                          designs=designs, monitor_ns=samples), sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
