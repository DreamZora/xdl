"""Deterministic two-state trials, independent scoreboards and functional coverage."""

from dataclasses import dataclass
import json
import random

from .formal import run


def stimulus(top, seed, count):
    """Drive sampled inputs in name order, with a mandatory initial reset."""
    if count < 1:
        raise ValueError("empty run")
    generator = random.Random(seed)
    inputs = []
    for i in range(count):
        frame = {}
        for name, width in sorted(top.data.items()):
            if name == top.reset:
                frame[name] = int(i == 0 or generator.randrange(16) == 0)
            else:
                frame[name] = generator.getrandbits(width)
        inputs.append(frame)
    return inputs


@dataclass(frozen=True)
class Frame:
    step: int
    inputs: dict[str, int]
    before: dict[str, int] | None
    after: dict[str, int]


def validate(values, widths):
    if not isinstance(values, dict) or values.keys() != widths.keys():
        raise ValueError(f"expected pins {list(widths)}, got {values}")
    for key, value in values.items():
        if type(value) is not int or not 0 <= value < (1 << widths[key]):
            raise ValueError(f"{key} is not a known {widths[key]}-bit value: {value}")


def simulate(command, top, inputs):
    """Reject partial output, unknown bits, non-interpreter runs and stale input shapes."""
    if not inputs or (top.clock and inputs[0].get(top.reset) != 1):
        raise ValueError("need samples and an initial reset for synchronous circuits")
    for values in inputs:
        validate(values, top.data)
    lines = "".join(json.dumps({"inputs": row}) + "\n" for row in inputs)
    output = run([*command, "--sim", "-"], stdin=lines)
    results = [json.loads(row) for row in output.splitlines()]
    summary = dict(samples=len(inputs), checked=0, engine="interpreter", status="ok")
    if len(results) != len(inputs) + 1 or results[-1] != summary:
        raise RuntimeError(f"invalid interpreter completion: {results[-1:]}")
    frames = []
    for step, (values, row) in enumerate(zip(inputs, results), 1):
        if row["sample"] != step:
            raise RuntimeError(f"sample out of order at {step}")
        if top.clock and step > 1:
            validate(row["before"], top.outputs)
        elif row["before"] is not None:
            raise RuntimeError(f"unexpected before sample at {step}")
        validate(row["after"], top.outputs)
        frames.append(Frame(step, values, row["before"], row["after"]))
    return frames


def score(top, frames, reference, monitor, events):
    """
    reference(inputs) yields (before, after) per sample.
    monitor(previous, current) returns (trigger, ok) at the SAT observation phase.
    events(frame) returns all bin names mapped to booleans, including misses.
    """
    if not frames:
        raise ValueError("empty trace")
    observation = "before" if top.clock else "after"
    previous, first = None, {}
    coverage = {}
    counts = {"before": 0, "after": 0, "activation": 0, "assertion_failures": 0}
    expected = reference([row.inputs for row in frames])
    for frame, (prior, post) in zip(frames, expected, strict=True):
        for phase, gold in [("before", prior), ("after", post)]:
            actual = getattr(frame, phase)
            if actual is None and gold is None:
                continue
            validate(gold, top.outputs)
            validate(actual, top.outputs)
            counts[phase] += 1
            if actual != gold:
                failure = dict(step=frame.step, phase=phase, actual=actual, expected=gold)
                first.setdefault("difference", failure)
                if phase == observation:
                    first.setdefault("equivalence", failure)
        if not top.clock or frame.step > 1:
            hit, ok = monitor(previous, frame)
            if hit:
                counts["activation"] += 1
                first.setdefault("activation", dict(step=frame.step))
                if not ok:
                    counts["assertion_failures"] += 1
                    first.setdefault("assertion", dict(step=frame.step, phase=observation,
                                                       actual=getattr(frame, observation)))
        bins = events(frame)
        if previous is None:
            if not bins:
                raise ValueError("empty coverage definition")
            coverage = {k: dict(hits=0, first=None) for k in bins}
        if bins.keys() != coverage.keys():
            raise ValueError("coverage definition changed during replay")
        for key, hit in bins.items():
            if hit:
                coverage[key]["hits"] += 1
                if coverage[key]["first"] is None:
                    coverage[key]["first"] = frame.step
        previous = frame
    missing = sorted(k for k, value in coverage.items() if not value["hits"])
    if "difference" in first or "assertion" in first:
        status = "failed"
    elif missing or not counts["activation"]:
        status = "uncovered"
    else:
        status = "sampled"
    return dict(status=status, counts=counts, first=first, coverage=coverage, missing=missing)
