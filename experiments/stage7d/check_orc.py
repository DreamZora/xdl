"""Check the optional Rust ORC engine against frozen independent CLI traces."""

import argparse
from dataclasses import dataclass
from io import BytesIO
from itertools import islice
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from ..orc.__main__ import FAULT_CASES
from ..orc.measure import completion, encoded
from ..stage5.runner import edit
from ..stage6a.oracle import load_cases, vectors_text
from .cases import SUITES, prepare, workloads
from .measure import compare, digest
from .widths import WORD, word_vectors


@dataclass(frozen=True)
class Check:
    work: Path
    compiler: Path
    standalone: Path

    def run(self, cmd):
        return subprocess.run(cmd, cwd=self.work, capture_output=True, timeout=60,
                              env={} if cmd[0] == self.standalone else None)

    def variants(self, cmd, path, *, supported=True):
        default = [*cmd, "--sim", path]
        yield "interpreter", [self.standalone, *default[1:]]
        yield "interpreter", default
        if supported:
            yield "orc", [*default, "--engine", "orc"]
            yield "orc", [*default, "--engine", "orc", "--batch-size", "256"]

    def success(self, cmd, n, observations, *, checks=True, supported=True):
        path = "checked.jsonl" if checks else "inputs.jsonl"
        for engine, args in self.variants(cmd, path, supported=supported):
            result = self.run(args)
            if result.returncode or result.stderr:
                raise ValueError(f"{args}: exit {result.returncode}, {result.stderr!r}")
            end = encoded(dict(engine=engine, status="ok", samples=n, checked=n if checks else 0))
            compare(result.stdout, observations + end)

    def mismatch(self, cmd, observations, index, phase, signal, expected, actual, inputs):
        detail = (f": E_MISMATCH: sample {index} phase={phase} signal={signal} "
                  f"expected={expected} actual={actual} inputs=").encode()
        detail += encoded(inputs).strip() + b" in "
        prefix = b"".join(islice(BytesIO(observations), index - 1))
        error = None
        for _, args in self.variants(cmd, "fault.jsonl"):
            result = self.run(args)
            if (result.returncode != 1 or detail not in result.stderr
                    or result.stderr.count(b"\n") != 1):
                raise ValueError(f"{args}: expected {detail!r}, got exit {result.returncode} "
                                 f"and {result.stderr!r}")
            compare(result.stdout, prefix)
            if error is None:
                error = result.stderr
            compare(result.stderr, error)  # Include the source span and resolved parameters.

    def reject(self, cmd, reason):
        args = [*cmd, "--sim", "checked.jsonl", "--engine", "orc"]
        result = self.run(args)
        if (result.returncode != 1 or result.stdout or b"E_TARGET:" not in result.stderr
                or reason not in result.stderr.lower()):
            raise ValueError(f"{args}: expected E_TARGET ({reason!r}), got exit {result.returncode}, "
                             f"{result.stdout[:200]!r} {result.stderr!r}")


def replay(check, case, offset):
    n, rust, _, _ = prepare(case, check.work)
    observations = rust.removesuffix(completion("interpreter", n))
    cmd = case.args(check.compiler)
    for checks in (False, True):
        check.success(cmd, n, observations, checks=checks)

    # Probe both sides of a full write. A malformed later record must never
    # replace the first mismatch or erase its successful output prefix.
    index = 255 + offset % 3
    with (check.work / "checked.jsonl").open("rb") as rows:
        prefix = b"".join(islice(rows, index - 1))
        bad = json.loads(next(rows))
    phase = "before" if "before" in bad and offset % 2 == 0 else "after"
    values = bad["before" if phase == "before" else "expect"]
    signal = next(iter(values))
    actual = values[signal]
    values[signal] ^= 1
    (check.work / "fault.jsonl").write_bytes(prefix + encoded(bad) + b"{\n")
    check.mismatch(cmd, observations, index, phase, signal, values[signal], actual, bad["inputs"])
    print(f"{case.name}: {n} samples, first mismatch {index}/{phase} ok")
    return n


def early_samples(case):
    """FIFO handshakes use current inputs. A counter shows its previous state."""
    for i, (inputs, after, *before) in enumerate(case.vectors):
        old = None
        if i and "rst" in inputs:
            old = before[0] if before else case.vectors[i - 1][1]
        yield encoded(dict(sample=i + 1, before=old, after=after))


def historical(check):
    cases = [c for c in load_cases() if c.top in FAULT_CASES]
    total = sum(len(c.vectors) for c in cases)
    if (len(cases), total) != (9, 930):
        raise ValueError("ORC coverage changed")
    faults = set()
    for c in cases:
        cmd = [check.compiler, "input.xum"]
        for key, value in c.params.items():
            cmd.extend(("-P", f"{key}={value}"))
        source = check.work / "input.xum"
        source.write_text(c.source.read_text())
        vectors = vectors_text(c)
        (check.work / "checked.jsonl").write_text(vectors)
        observations = b"".join(early_samples(c))
        check.success(cmd, len(c.vectors), observations)
        params, old, new, diff = FAULT_CASES[c.top]
        if params != c.params:
            continue
        source.write_text(edit(c.source.read_text(), old, new))
        (check.work / "fault.jsonl").write_text(vectors)
        match = re.fullmatch(r"(\d+): (\w+)=(\d+) (before|expected)_\2=(\d+)", diff)
        if not match:
            raise ValueError(diff)
        sample, pin, actual, label, expected = match.groups()
        phase = "before" if label == "before" else "after"
        check.mismatch(cmd, observations, int(sample), phase, pin, expected, actual,
                       c.vectors[int(sample) - 1][0])
        faults.add(c.top)
    if faults != FAULT_CASES.keys():
        raise ValueError(f"incomplete fault coverage {faults}")
    print(f"6a: {len(cases)} configurations, {total} samples, {len(faults)} source faults ok")


def boundaries(check):
    (check.work / "Word.xum").write_text(WORD)
    for width in (128, 129):
        cmd = [check.compiler, "Word.xum", "-P", f"W={width}"]
        rows = list(word_vectors(width))
        (check.work / "checked.jsonl").write_bytes(b"".join(
            encoded(dict(inputs=pins, expect=after)) for pins, after in rows))
        trace = b"".join(encoded(dict(sample=i, before=None, after=after))
                         for i, (_, after) in enumerate(rows, 1))
        check.success(cmd, len(rows), trace, supported=width == 128)
        if width == 128:
            check.reject([check.standalone, *cmd[1:]], b"orc")
        else:
            check.reject(cmd, b"128")

    # Also reject a 129-bit intermediate with only narrow-enough ports.
    adder, = (c for c in load_cases() if c.top == "Adder" and c.params == {"W": 65})
    (check.work / "checked.jsonl").write_bytes(encoded(dict(inputs=dict(a=0, b=0, cin=0))))
    check.reject([check.compiler, adder.source, "-P", "W=128"], b"128")
    print("Word[128] ok, standalone ORC and 129-bit ports/intermediates rejected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path, help="xumi with llvm-orc")
    parser.add_argument("--standalone", required=True, type=Path, help="xumi without LLVM")
    args = parser.parse_args()
    binaries = [p.resolve(strict=True) for p in (args.compiler, args.standalone)]
    before = list(map(digest, binaries))
    with TemporaryDirectory() as tmp:
        check = Check(Path(tmp), *binaries)
        boundaries(check)
        historical(check)
        cases = [case for suite in SUITES for case in workloads(suite)]
        total = sum(replay(check, case, i) for i, case in enumerate(cases))
        if (len(cases), total) != (10, 148955):
            raise ValueError("7d coverage changed")
    if list(map(digest, binaries)) != before:
        raise ValueError("compiler changed during run")
    print(f"7d: {len(cases)} graphs, {total} samples, {len(cases)} injected mismatches ok")


if __name__ == "__main__":
    main()
