"""Baseline made before the behavioral diff candidate is exposed."""
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.constant_math.hold.checks import command, simulate
from experiments.constant_math.hold.hardware import FORMATS, hardware
from .oracle import expectations

PUBLIC = Path(__file__).resolve().parent / "public"
WIDTHS = (1, 5, 17)


def check_design(work, exe, source, case):
    args = command(exe, source, case.params)
    simulate(work, args, case)
    costs = {}
    for fmt in FORMATS:
        raw = hardware(work, args, case, fmt)[1]
        costs[fmt] = dict(ff=raw["ff"], logic=raw["logic"])
    return costs


def known(exe):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        report = []
        for w in WIDTHS:
            cases, summary = expectations(w)
            for arm in ("old", "draft"):
                summary[arm+"_cost"] = check_design(work, exe, PUBLIC/f"{arm}.xdl", cases[arm])
            report.append(summary)
        return report
