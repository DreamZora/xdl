"""Frozen independent expected pins for the encoder calibration receipt."""
from fractions import Fraction
import json
from pathlib import Path
import random

FAULTS = ("half_up", "mask_bit", "short", "free_run")


def packet(inputs, fault=None):
    raw = inputs["sample"]
    value = Fraction(raw if raw < 1024 else raw - 2048, 16)
    ticks = round(value)
    if fault == "half_up" and value.denominator == 2:
        ticks = (value.numerator + 1) // 2
    word = inputs["probe"] * 1024 + inputs["suspect"] * 512
    word += (value.denominator != 1) * 256 + ticks % 256
    old = inputs["prior"]
    mask = inputs["allow"] ^ int(fault == "mask_bit")
    # Select independently at each coordinate, then compare entire words.
    merged = sum((word if mask & 2**bit else old) & 2**bit for bit in range(13))
    return merged + (merged != old) * 8192


def stimulus():
    # rst, step, offer, raw, probe, suspect, prior, allow
    directed = [
        (1, 1, 1, 1023, 7, 1, 8191, 8191),
        (0, 1, 1, 8, 1, 1, 1, 8191),
        (0, 0, 1, 0, 7, 1, 0, 0),
        (0, 1, 1, 2024, 2, 0, 0, 8191),
        (0, 1, 0, 16, 3, 0, 0, 8191),
        (0, 0, 1, 0, 6, 0, 0, 8191),
        (0, 1, 1, 1023, 4, 0, 0, 8191),
        (0, 1, 1, 1024, 5, 0, 8191, 8191),
        (0, 1, 1, 2040, 0, 0, 8191, 0),
        (1, 0, 1, 2032, 0, 1, 0, 8191),
        (0, 1, 1, 0, 0, 0, 0, 8191),
    ]
    keys = ("rst", "step_en", "offer", "sample", "probe", "suspect", "prior", "allow")
    for row in directed:
        yield dict(zip(keys, row))
    rng = random.Random(63871)
    for i in range(2048 + 8192):
        if i % 211 == 0:
            yield dict(zip(keys, (0, 0, 1, 91, 3, 1, 49, 0)))
        if i % 67 == 0:
            yield dict(zip(keys, (0, 1, 0, 0, 0, 0, 0, 8191)))
        sample = i if i < 2048 else rng.randrange(2048)
        mask = 8191 if i < 2048 else i - 2048
        yield dict(zip(keys, (0, 1, 1, sample, rng.randrange(8), rng.randrange(2),
                              rng.randrange(8192), mask)))
    for _ in range(3):
        yield dict(zip(keys, (0, 1, 0, 1023, 0, 1, 0, 0)))


def rows(fault=None):
    accepted = []
    depth = 2 if fault == "short" else 3

    def pins():
        current = accepted[-depth] if len(accepted) >= depth else None
        return dict(done=int(current is not None), report=current or 0)

    for index, drive in enumerate(stimulus()):
        row = dict(inputs=drive)
        if index:
            row["before"] = pins()
        if drive["rst"]:
            accepted.clear()
        elif drive["step_en"] or fault == "free_run":
            accepted.append(packet(drive, fault) if drive["offer"] else None)
        row["expect"] = pins()
        yield row


def first(fault):
    for number, (ref, bad) in enumerate(zip(rows(), rows(fault)), 1):
        for phase in ("before", "expect"):
            if ref.get(phase) != bad.get(phase):
                return dict(sample=number, phase="after" if phase == "expect" else phase,
                            wanted=ref[phase], got=bad[phase])
    raise ValueError(f"unobserved {fault}")


def trace():
    return "".join(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n" for row in rows())


if __name__ == "__main__":
    Path("vectors.jsonl").write_text(trace())
    Path("faults.json").write_text(json.dumps({k: first(k) for k in FAULTS}, indent=2) + "\n")
