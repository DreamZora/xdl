"""Bindings and independent expectations of the frozen public workloads."""
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from types import SimpleNamespace

from ...baselines import rle
from ...baselines.runner import project
from ...conv import faults, oracle, project as conv
from ...example_history import ROOT
from ...rle_fifo import oracle as encoded, runner
from ...round1.monitor.properties import Event
from ...stage8b.simulation.trace import project as numeric
from ...window import oracle as window
from ...window.__main__ import SOURCE, FAULTS
from .check import Binding

# The original FIFO used hand-packed words.
ENCODER_FAULTS = {
    **{key: (Path(file).with_suffix(".xdl").name, old, new)
       for key, (file, old, new) in runner.EXTRA.items()},
    "wrap": rle.FAULTS["wrap"][:3],
    "flag_bypass": ("BufferedRle.xdl", "bit_at(queue.data_out, 16)", "encoder.last_out"),
}


class Bytes:
    closed = False

    def __call__(self, edge, ref, take, give):
        if take:
            self.closed = edge.pins["last_in"]
        return take, edge.before["length_out"] if give else 0, self.closed and not edge.pins["valid_in"]


class Windows:
    def __init__(self, case):
        self.index = 0
        self.case = case

    def __call__(self, edge, ref, take, give):
        y, x = divmod(self.index, self.case.width)
        if take:
            self.index = (self.index + 1) % (self.case.width * self.case.height)
        return int(take and x >= 2 and y >= 2), give, not edge.pins["valid_in"]


class Words:
    publication = Event("publish", "before", "publish", (("before", "tag"),))

    def __call__(self, edge, ref, take, give):
        credit = 0
        if self.publication.compare(edge, ref):
            # Every seven committed K blocks produce one tile. Only 3 rows of
            # the final tile pair and 1 column of every right tile are valid.
            tile = edge.before["tag"] // 7
            credit = (3 if tile >= 16 else 4) * (1 if tile & 1 else 4)
        return credit, give, not credit


@dataclass(frozen=True)
class Workload:
    name: str
    binding: Binding
    rows: list
    widths: dict
    build: object
    mutations: dict
    fault_rows: list | None = None


def _encoder(depth, work, compiler):
    # Read the pre-refresh sources by their original filenames, not the
    # development wrapper and FIFO that carry the new suffix.
    sources = [Path(file).with_suffix(".xdl") for file in runner.spec(depth).SOURCES]
    command = project(work, compiler, SimpleNamespace(SOURCES=sources), source_root=ROOT)
    return command + (["-P", f"D={depth}"] if depth else [])


def _raster(case, work, compiler):
    (work / SOURCE.name).write_bytes(SOURCE.read_bytes())
    return [compiler, SOURCE.name, *(arg for k, v in case.params.items() for arg in ("-P", f"{k}={v}"))]


def as_tuples(rows):
    return [(r["inputs"], r["after"], r["before"]) for r in rows]


def workloads(quick=False):
    for depth in encoded.DEPTHS:
        rows, _ = encoded.suite(depth)
        mutations = {}
        for key, table in runner.DIFFERENCES.items():
            if depth in table:
                src = ENCODER_FAULTS[key] if key in ENCODER_FAULTS else rle.FAULTS[key][:3]
                mutations[key] = (*src, table[depth])
        binding = Binding("run", ("data_out", "length_out", "last_out"),
                          "last_out", "bytes", depth + 2, Bytes)
        yield Workload(f"rle{depth}", binding, rows, rle.OUTPUTS, partial(_encoder, depth), mutations)
    for case in window.CASES[:1] if quick else window.CASES:
        widths = case.ports[1]
        rows = [(r["inputs"], numeric(r["after"], widths), numeric(r["before"], widths))
                for r in window.model(case, window.stimuli(case))]
        binding = Binding("window", ("left", "top_y", "last_out", "pixels"),
                          "last_out", "windows", 1, partial(Windows, case))
        mutations = {}
        if case == window.CASES[0]:
            for key, (old, new, (n, phase, pin, want, got)) in FAULTS.items():
                mutations[key] = SOURCE.name, old, new, (n, phase, pin, int(want, 2), int(got, 2))
        yield Workload(case.name, binding, rows, widths, partial(_raster, case), mutations)
    binding = Binding("write", ("out_addr", "out_sum", "out_value", "last"),
                      "last", "words", 16, Words, "finished")
    rows, _ = oracle.corpus(quick)
    mixed, _ = oracle.corpus(True)
    mutations = {}
    for key in ("overwrite", "early_finish", "late_address", "no_reservation", "tail_k"):
        file, old, new = faults.MUTATIONS[key]
        n, _, pin = faults.FIRST[key]
        mutations[key] = f"{file}.xdl", old, new, (n, "after", pin)
    yield Workload("writeback", binding, as_tuples(rows), conv.OUTPUTS, conv.materialize,
                   mutations, as_tuples(mixed))
