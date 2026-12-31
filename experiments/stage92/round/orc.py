"""Optional two-state ORC replay. Require explicit, separate unsupported-target diagnostics."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.stage6a.oracle import vectors_text
from experiments.stage78lang.replay import call, digest, require

from . import CANDIDATE, HERE, ROOT
from .precision import POINTS, expected, expected_notices, words
from .projects import command, execute, setup


def vectors(w, f, n):
    rows = []
    for word in words(w, f, n):
        if "x" in word:
            continue
        value = int(word, 2)
        result = expected(value, w, f, n)
        r = w - f + 1
        pins = dict(rounded=int(result[:r], 2), inexact=int(result[r]),
                    limited=int(result[r+1:-1], 2), clipped=int(result[-1]))
        rows.append((dict(data_in=value), pins))
    return rows


def verify(work, cmd, rows, notices, rejection=None):
    (work / "sim.jsonl").write_text(vectors_text(SimpleNamespace(vectors=rows)))
    args = ["--sim", "sim.jsonl", "--engine", "orc", "--batch-size", "64"]
    if rejection:
        message = call(work, *cmd, *args, fails=True)
        require(message.endswith(rejection), message)
        return
    output = execute(work, cmd, *args, notices=notices)
    *trace, trailer = [json.loads(line) for line in output.splitlines()]
    require(trailer == dict(engine="orc", checked=len(rows), samples=len(rows), status="ok"), trailer)
    for sample, (record, (_, after, *before)) in enumerate(zip(trace, rows, strict=True), 1):
        require(record == dict(sample=sample, after=after, before=before[0] if before and sample > 1 else None),
                (sample, record, before, after))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--root", type=Path, default=CANDIDATE)
    args = parser.parse_args()
    exe, root = args.compiler.resolve(), args.root.resolve()
    total = 0
    with TemporaryDirectory() as d:
        work = Path(d)
        for w, f, n in POINTS:
            cmd = [exe, HERE / "Pair.xum", "--library-root", root,
                   "-P", f"W={w}", "-P", f"F={f}", "-P", f"N={n}"]
            rows = vectors(w, f, n)
            rejection = ("XRoundEven.xdl:4:8: E_TARGET: LLVM ORC supports values up to 128 bits, "
                         "got 129 bits (end column 15)" if w == 129 else None)
            verify(work, cmd, rows, expected_notices(w, f, n), rejection)
            if not rejection:
                total += len(rows)
        archive = json.loads((HERE / "results.json").read_bytes())
        for name in ("MeterTx", "Conv"):
            for arm in ("manual", "library"):
                directory = work / (name + arm)
                directory.mkdir()
                case = setup(directory, name, arm)
                cmd = command(directory, exe, root, name, arm)
                rejection = ("TileQueue.xdl:16:13: E_TARGET: LLVM ORC does not support memory act0. "
                             "Use the interpreter (end column 17)" if name == "Conv" else None)
                verify(directory, cmd, case.rows, case.notices, rejection)
                require(digest(directory / "sim.jsonl") == archive["projects"][name][arm]["vectors"],
                        (name, arm, "stimulus changed"))
                if not rejection:
                    total += len(case.rows)
    print("PASS", total, "two-state ORC samples, 3 E_TARGET rejections")


if __name__ == "__main__":
    main()
