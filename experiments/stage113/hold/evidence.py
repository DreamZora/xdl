"""Independent pins, state costs and paired edit preflight."""
import json
from pathlib import Path

from experiments.constant_math.hold.checks import command, invoke, simulate, successful
from experiments.constant_math.hold.fixtures import Case
from experiments.constant_math.hold.hardware import FORMATS, hardware
from experiments.stage39c import require
from .oracle import station_source, rows

HERE = Path(__file__).parent
WIDTHS = (1, 5, 17)


def design(top, w, edit):
    if top == "publish":
        inputs = dict(rst=1, west=w, east=w, north=w, good=1)
        outputs = dict(a=w, b=w, c=w, valid=1)
    else:
        inputs = dict(rst=1, token=w, granted=1, status=w)
        outputs = dict(issue=w, grant=1, board=w)
    return Case(top, dict(W=w), {}, inputs, outputs, {}, list(rows(top, w, edit)))


def exercise(work, exe, top, w, edit, file):
    case = design(top, w, edit)
    args = command(exe, file, case.params)
    if top == "publish":
        args += ["--lib", "station.xum"]
    simulate(work, args, case)
    costs = {fmt: hardware(work, args, case, fmt)[1] for fmt in FORMATS}
    return dict(width=w, cycles=len(case.rows), costs=costs)


def prepare(work):
    (work/"station.xum").write_bytes((HERE/"station/station.xum").read_bytes())
    for edit in ("base", "extra", "rewire", "rename"):
        (work/f"{edit}.xum").write_text(station_source(edit))
    for edit in ("old", "draft"):
        (work/f"{edit}.xum").write_bytes((HERE/f"edit/{edit}.xum").read_bytes())


def known_cases(work, exe):
    result = {}
    for edit in ("base", "extra", "rewire", "rename", "old", "draft"):
        top = "badge" if edit in ("old", "draft") else "publish"
        result[edit] = []
        for w in WIDTHS:
            result[edit].append(exercise(work, exe, top, w, edit, f"{edit}.xum"))
    for edit in ("extra", "rewire", "old", "draft"):
        badge = edit in ("old", "draft")
        for w, report in zip(WIDTHS, result[edit], strict=True):
            expected = design("badge", w, "answer") if badge else design("publish", w, "base")
            actual = design(expected.top, w, edit)
            index = next(i for i, (a,b) in enumerate(zip(expected.rows, actual.rows), 1)
                         if a["expect"] != b["expect"])
            args = command(exe, f"{edit}.xum", expected.params)
            if not badge:
                args += ["--lib", "station.xum"]
            inputs = "".join(json.dumps(row)+"\n" for row in expected.rows)
            mismatch = invoke(work, [*args, "--sim", "-"], inputs)
            require(mismatch.returncode == 1
                    and f"E_MISMATCH: sample {index} phase=after" in mismatch.stderr,
                    mismatch.stderr)
            report["first_error"] = mismatch.stderr.strip()
    return result
