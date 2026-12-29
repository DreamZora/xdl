"""Does statically removing the comparison help when there is no full beat?"""
from pathlib import Path
import argparse
import json
from tempfile import TemporaryDirectory

from experiments.constant_math.hold.fixtures import fragment
from experiments.stage39c import require
from experiments.stage5.runner import edit
from . import SOURCE
from .__main__ import replay


def compare(work, old, candidate):
    # Keep the bus width fixed across incomplete, exact and split transfers.
    cases = [fragment(64, length) for length in (1, 8, 9)]
    control = edit(SOURCE.read_text(), "        next complete_q = take ? (beat < WHOLE) : complete_q",
                   """        if BYTES < WORD_BYTES {
            let full: bit = 0
        } else {
            let full = beat < WHOLE
        }
        next complete_q = take ? full : complete_q""")
    local = edit(control, "    sync rising", """    const fn partial_only(n: pos, stride: pos) -> bool {
        return n < stride
    }
    sync rising""")
    local = edit(local, "if BYTES < WORD_BYTES", "if partial_only(BYTES, WORD_BYTES)")
    original = list(replay(work, old, control, cases))
    migrated = list(replay(work, candidate, local, cases))
    require(original == migrated, "static branch changed the comparison")
    return {case.params["BYTES"]: cost for case, (_, cost) in zip(cases, migrated, strict=True)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        report = compare(Path(tmp), args.baseline.resolve(strict=True), args.compiler.resolve(strict=True))
        print(json.dumps(report, indent=2, sort_keys=True))
