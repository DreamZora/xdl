"""Identify what gets lost when a private count is copied or made configurable."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.constant_math.hold.checks import command, invoke, simulate
from experiments.stage5.runner import edit
from experiments.stage39c import require
from . import CASES, SOURCE


def baseline(work, exe):
    text = SOURCE.read_text()
    path = work / "fragment.xdl"
    path.write_text(text)
    for case in CASES:
        simulate(work, command(exe, path.name, case.params), case)

    exact_eight = CASES[-2]
    dimension = "$bits($ceil_div(BYTES, WORD_BITS / 8))"
    public = edit(text, "BYTES: pos = 23]", "BYTES: pos = 23, TOTAL: pos = $ceil_div(BYTES, WORD_BITS / 8)]")
    public = edit(public, "    const TOTAL = $ceil_div(BYTES, WORD_BYTES)\n", "")
    bad = [
        ("invisible", edit(text, dimension, "$bits(TOTAL)"), {}, "E_NAME"),
        ("too-small", edit(text, dimension, "$bits($ceil_div(BYTES, WORD_BITS / 8) - 1)"),
         {}, "E_RANGE"),
        ("wrong-total", edit(public, dimension, "$bits(TOTAL)"), {"TOTAL": 9},
         "E_MISMATCH: sample 4 phase=after signal=tail expected=0 actual=1"),
    ]
    errors = {}
    for name, source, extra, expected in bad:
        path.write_text(source)
        args = command(exe, path.name, exact_eight.params | extra)
        vectors = "".join(json.dumps(row) + "\n" for row in exact_eight.rows)
        result = invoke(work, [*args, "--sim", "-"], vectors)
        require(result.returncode == 1 and expected in result.stderr, (name, result))
        errors[name] = result.stderr.strip()
    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    with TemporaryDirectory() as tmp:
        print(json.dumps(baseline(Path(tmp), parser.parse_args().compiler.resolve(strict=True)),
                         sort_keys=True, indent=2))
