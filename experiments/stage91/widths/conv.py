"""Revisit the formerly rejected 26-bit Quant substitution without changing rounding."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..projects.__main__ import EXAMPLES, arithmetic, check_log, measure, variants
from .__main__ import execute, ROOT


def compare(compiler, work):
    inputs = list(arithmetic("conv"))
    (work / "test.jsonl").write_text("".join(json.dumps(row) + "\n" for row in inputs))
    original = (EXAMPLES / "conv/Quant.xdl").read_text()
    result = {}
    for tag, source, lib in variants("conv", original, narrow_member="narrow"):
        if tag not in ("original", "narrow"):
            continue
        (work / "Quant.xum").write_text(source)
        args = ["--library-root", ROOT / lib] if lib else []
        top = EXAMPLES / "conv/Writeback.xdl"
        for label, files, action in (
            ("sim", ["Quant.xum"], ["--sim", "test.jsonl"]),
            (tag, ["Quant.xum"], ["--emit", "v"]),
            (tag + "_parent", [top, "--lib", "Quant.xum"], ["--emit", "v"]),
        ):
            proc = execute(work, compiler, *files, *args, *action)
            if proc.returncode or len(proc.stderr.splitlines()) != int(bool(lib)):
                raise ValueError((label, proc.stderr))
            if lib and any(s not in proc.stderr for s in ("NOTICE N_UNVERIFIED_PARAMS:",
                                                         "std.numeric.narrow", '"W": 26')):
                raise ValueError(proc.stderr)
            if label == "sim":
                check_log(proc.stdout, len(inputs))
            else:
                (work / f"{label}.v").write_text(proc.stdout)
        result[tag] = measure(work, tag, "Quant", True)
        result[tag]["parent"] = measure(work, tag + "_parent", "Writeback", False)
    if len(inputs) != 22424 or not result["narrow"]["sat_equivalent"]:
        raise ValueError(result)
    return dict(samples=len(inputs), **result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        print(json.dumps(compare(args.compiler.resolve(), Path(temp)), sort_keys=True))
