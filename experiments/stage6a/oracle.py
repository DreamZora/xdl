"""Freeze the stimuli and verify every sample without deriving it from candidate IR."""

from hashlib import sha256
import json
import re

from ..stage5.oracle import Case
from ..stage5.runner import FAULTS, edit
from ..syntax import measure_backends, suite
from ..syntax.verify_rtl import ROOT

# Inventory, stimuli and outputs, including pre-edge handshakes, from ac7394c3396c.
DIGEST = "073ebf6dc26525f50f18ae564af1d81c059649ed141cedc407c76011a3cb56d0"
TOPS = dict(encoder="Encoder", mux="Mux", adder="Adder", alu="Alu", blink="Blink",
            counter="Counter", shift="ShiftIn", pwm="Pwm", edge_detect="EdgeDetect",
            detect101="Detect101", arbiter="Arbiter", pipeline="Pipeline",
            elastic="Elastic", fifo2="Fifo2")
DRIVERS = {"Adder": "9:19", "Blink": "13:21", "Fifo2": "21:26"}


def load_cases() -> tuple[Case, ...]:
    cases = list(suite.cases(("next",), examples=ROOT / "examples"))
    if (len(cases), sum(len(v) for _, _, v in cases)) != (36, 3746):
        raise ValueError("expected 36 common cases and 3746 samples")
    cases.append(("adder", {"W": 65}, measure_backends.vectors("Adder")))
    ordered = sorted(cases, key=lambda c: (c[0], sorted(c[1].items())))
    data = json.dumps(ordered, sort_keys=True, separators=(",", ":"))
    if sha256(data.encode()).hexdigest() != DIGEST:
        raise ValueError("configuration or vector drift in 6a reference")
    return tuple(Case(ROOT / "examples" / name / "next.xum", TOPS[name], params, tuple(v))
                 for name, params, v in cases)


def vectors_text(case, *, checks=True):
    rows = []
    for i, (inputs, after, *before) in enumerate(case.vectors):
        row = dict(inputs=inputs)
        if checks:
            row["expect"] = after
        if checks and i and before:  # State is unknown before the first reset.
            row["before"] = before[0]
        rows.append(json.dumps(row, separators=(",", ":")) + "\n")
    return "".join(rows)


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError(f"duplicate JSON key: {pairs}")
    return result


def _check(line, expected, label):
    actual = json.loads(line, object_pairs_hook=_unique_object)
    # Python equality alone would allow false == 0 and 1.0 == 1.
    if json.dumps(actual, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError(f"{label}: expected {expected}, got {actual}")


def _samples(case, lines):
    for i, line in enumerate(lines):
        inputs, after, *before = case.vectors[i]
        old = None
        if i and "rst" in inputs:
            # Elastic and Fifo2 use the current ready input. All other clocked
            # outputs in this pinned suite depend only on the previous state.
            old = before[0] if before else case.vectors[i-1][1]
        _check(line, dict(sample=i+1, before=old, after=after), f"sample {i+1}")


def verify_trace(case, stdout, *, checks=True):
    lines = stdout.splitlines()
    n = len(case.vectors)
    if not n or len(lines) != n + 1:
        raise ValueError(f"expected {n} samples plus completion, got {len(lines)} lines")
    _samples(case, lines[:-1])
    _check(lines[-1], dict(engine="interpreter", status="ok", samples=n, checked=n if checks else 0),
           "completion")


def fault_source(case):
    params, old, new, _ = FAULTS[case.top]
    if case.params != params:
        raise ValueError(f"wrong fault configuration {case.top} {case.params}")
    return edit(case.source.read_text(), old, new)


def verify_fault(case, result):
    """Match the first error observed with both RTL targets in stage 5."""
    diff = FAULTS[case.top][3]
    match = re.fullmatch(r"(\d+): (\w+)=(\d+) (before|expected)_\2=(\d+)", diff)
    if not match:
        raise ValueError(f"unknown stage 5 fault {diff}")
    index, signal, actual, phase, expected = match.groups()
    index = int(index)
    phase = "before" if phase == "before" else "after"
    detail = (f"sample {index} phase={phase} signal={signal} "
              f"expected={expected} actual={actual}")
    prefix = f"input.xum:{DRIVERS[case.top]}: E_MISMATCH: {detail} inputs="
    lines = result.stdout.splitlines()
    if (result.returncode != 1 or len(lines) != index - 1 or
            not result.stderr.startswith(prefix)):
        raise ValueError(f"expected {prefix} after {index-1} samples with exit 1, got {result.returncode} "
                         f"and {result.stderr.strip()!r}")
    _samples(case, lines)
    inputs, _ = json.JSONDecoder(object_pairs_hook=_unique_object).raw_decode(
        result.stderr[len(prefix):])
    _check(json.dumps(inputs), case.vectors[index-1][0], "fault inputs")
    return detail
