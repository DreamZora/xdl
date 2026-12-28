"""Separate decisions for the two complete acquisitions. Never pool latency samples."""
from pathlib import Path

from ...stage72 import require
from ...stage74 import digest, encoded
from ...stage83legacy import read
from .. import HERE
from ..report import audit

FOLDER = Path(__file__).resolve().parent
FIRST = HERE / "samples.json.gz"
FIRST_SHA = "b3a8b997877434c44fb7f96f5a283ac8ff2720e7adea8ea9e37bdaf88a1701c8"


def compare(first, second):
    a, b = set(map(tuple, first)), set(map(tuple, second))
    both = {k[1:] for k in b if ("10", *k[1:]) in b and ("12", *k[1:]) in b}
    moved = {k for k in b-a if any(key[1:] == k[1:] for key in a)}
    return dict(repeated=sorted(a & b), first_only=sorted(a-b), second_only=sorted(b-a),
                other_cpu=sorted(moved), both_new_windows=sorted(both))


def check_pair(old, new, gate):
    require(0 <= gate["load1"] < 12, "admission load")
    require(old["intervals"]["12"]["end_ns"] < gate["time_ns"]
            < new["intervals"]["10"]["start_ns"], "acquisition order")
    for key in ("inputs", "controls", "timed", "tools", "kernel", "python"):
        require(encoded(old[key]) == encoded(new[key]), f"different {key}")


def review(folder=FOLDER):
    require(digest(FIRST) == FIRST_SHA, "changed shared-load archive")
    path = folder / "samples.json.gz"
    old, new, gate = read(FIRST), read(path), read(folder / "gate.json")
    check_pair(old, new, gate)
    legacy, replay = audit(old), audit(new)
    first, second = legacy["decision"], replay["decision"]
    return dict(first_sha256=FIRST_SHA, second_sha256=digest(path), first=first, second=second,
                environment=replay["environment"],
                risks=compare(first["risks"], second["risks"]),
                long_not_confirmed=compare(first["long_not_confirmed"],
                                           second["long_not_confirmed"]))
