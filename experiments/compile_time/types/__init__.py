"""Bounded layout specialization, outside the language and compiler."""

from pathlib import Path
from experiments.example_history import ROOT as HISTORY
from experiments.sortnet import oracle

HERE = Path(__file__).resolve().parent
PLAIN = HERE / "plain"


def sorting():
    rows, stats = oracle.suite()
    vectors = [dict(inputs=pins, expect=after, **(dict(before=before) if i else {}))
               for i, (pins, after, before) in enumerate(rows)]
    assert stats["delivered"] == 611 and stats["flushed"] == 2
    return dict(clk=1, **oracle.INPUTS), oracle.OUTPUTS, vectors


def sorter_files(inline):
    top, records, compare = (HISTORY / s for s in oracle.SOURCES)
    return [top, records, compare if inline else HERE / "Exchange.xdl"]
