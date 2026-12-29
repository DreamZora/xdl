"""Validate 87e without substituting any measurement from the individual trials."""
import argparse
from pathlib import Path

from ..stage72 import encode, require
from ..stage74 import digest, encoded
from ..stage83legacy import read
from ..stage87cold.report import SECOND, tools as previous
from ..stage87mixed.report import audit
from . import HERE
from .controls import review
from .identity import SESSION, after_edits, tools

EDITS = SESSION / "results/cpu12.json.gz"
CONTROLS = HERE / "controls.json.gz"
PREVIOUS = "957aeb2f81a36fc04c0ae02ff47be3506af76cc0f7eeb92a02d3e6b578c97853"


def check_pair(gate, before, data):
    require(0 <= gate["load1"] < 12 and before["intervals"]["12"]["end_ns"]
            < gate["time_ns"] < data["intervals"]["10"]["start_ns"], "admission")
    require(before["tools"] == previous(SECOND) and data["tools"] == tools(), "wrong program")
    for key in ("inputs", "controls", "timed"):
        require(encoded(before[key]) == encoded(data[key]), "changed " + key)


def review_gate(gate, controls, edits):
    require(gate["controls_sha256"] == digest(controls) and gate["edit_sha256"] == digest(edits),
            "changed control or edit window")
    after_edits(read(edits), gate)
    checks = review(read(controls))
    require(not checks["risks"], "binding peak regression")
    return checks


def report(folder=HERE, controls=CONTROLS, edits=EDITS):
    gate = read(folder / "gate.json")
    checks = review_gate(gate, controls, edits)
    require(digest(SECOND / "samples.json.gz") == PREVIOUS, "different 87d archive")
    data = read(folder / "samples.json.gz")
    check_pair(gate, read(SECOND / "samples.json.gz"), data)
    summary = audit(data, expected_tools=tools())
    summary["extra_peaks"] = checks
    summary["samples_sha256"] = digest(folder / "samples.json.gz")
    return summary


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path, nargs="?", default=HERE)
    cli.add_argument("--controls", type=Path, default=CONTROLS)
    cli.add_argument("--edits", type=Path, default=EDITS)
    args = cli.parse_args()
    print(encode(report(args.folder, args.controls, args.edits)).decode(), end="")
