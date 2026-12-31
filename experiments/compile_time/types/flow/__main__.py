"""Replay the four minimum arbitration faults and recover the explicit project."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from experiments.stage78lang import require
from .. import PLAIN
from . import trace

HERE = Path(__file__).resolve().parent


def run(exe, work, k):
    rows, counts = trace(k)
    (work / "rows.jsonl").write_text("".join(json.dumps(row)+"\n" for row in rows))
    body = (HERE / "stream.xum").read_text()
    leaf = (PLAIN / "frame_mark.xum").read_text()
    expected = [dict(sample=i, before=row.get("before"), after=row["expect"])
                for i, row in enumerate(rows, 1)]
    expected.append(dict(checked=len(rows), engine="interpreter", samples=len(rows), status="ok"))

    def check(text, module=leaf, failure=None):
        (work / "stream.xum").write_text(text)
        opts = []
        if module:
            (work / "frame_mark.xum").write_text(module)
            opts = ["--lib", "frame_mark.xum"]
        result = subprocess.run([exe, "stream.xum", *opts, "-P", f"K={k}", "--sim", "rows.jsonl"],
                                cwd=work, text=True, capture_output=True, timeout=30)
        actual = [json.loads(line) for line in result.stdout.splitlines()]
        if failure:
            detail, passed = failure
            require(result.returncode == 1 and detail in result.stderr, result.stderr)
            require(actual == expected[:passed], (detail, len(actual)))
        else:
            require(not result.returncode and not result.stderr, result.stderr)
            require(actual == expected, "trajectory differs")

    check((HERE / "inline.xum").read_text(), module=None)
    check(body)
    check(body, leaf.replace("Mark", "Kind"),
          ("16:60: E_TYPE: expected Kind with matching layout, got Mark", 0))
    check(body, leaf.replace("Start, Data", "Data, Start"),
          ("16:60: E_TYPE: expected Mark with matching layout, got Mark at Mark code 0", 0))
    check(body.replace("push ? !take_b", "(req != 0) ? !take_b"),
          failure=("E_MISMATCH: sample 4 phase=before signal=grant expected=2 actual=1", 3))
    check(body.replace("tb = tb", "tb = ta"),
          failure=("E_MISMATCH: sample 4 phase=after signal=frame "
                   f"expected={rows[3]['expect']['frame']} actual={3*(1<<k)+rows[3]['inputs']['ta']}", 3))
    check(body)
    print(k, len(rows), counts)


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        for width in (4, 17):
            run(Path(sys.argv[1]).resolve(strict=True), Path(tmp), width)
