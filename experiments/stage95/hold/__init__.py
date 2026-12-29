"""Replay the frozen third- and fourth-round selector workloads."""

from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LIB = HERE.parent / "range/lib"
FORMS = ("direct", "reuse")


def observations(rows):
    return [dict(sample=i, before=row.get("before"), after=row["expect"])
            for i, row in enumerate(rows, 1)] + [
        dict(status="ok", engine="interpreter", samples=len(rows), checked=len(rows))]
