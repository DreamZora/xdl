"""Frozen, independent input and fault contracts for the original projects."""
from dataclasses import dataclass
from pathlib import Path

from .. import fft, noc
from ..baselines import rle
from ..conv import faults, project
from ..conv.hardware.structure import GRAPH as ARRAY
from ..conv.oracle import corpus
from ..noc.oracle import rows as fabric
from ..rle_fifo import runner as buffered
from ..round_robin import oracle as uart
from ..round_robin.__main__ import hierarchy
from ..syntax.verify_rtl import ROOT

HERE = Path(__file__).resolve().parent
SAMPLES = dict(RoundRobinTx=4104, Fft4=1610, Fabric=296, BufferedRle=4103, Conv=6770)
TARGETS = ("sv", "v", "rtlil", "gates")


@dataclass
class Project:
    inputs: dict
    outputs: dict
    graph: dict
    rows: list
    faults: dict
    mixed: list | None = None


def observations(trace):
    return [(r["inputs"], r["after"], r["before"]) for r in trace]


def original(work, top):
    """Materialize directly from the pre-existing project definitions and models."""
    if top == "Conv":
        project.stage_sources(work)
        module, old, new = faults.MUTATIONS["early_finish"]
        tests = dict(
            early_finish=(module + ".xdl", old, new, (2224, "after", "finished", 0, 1)),
            wrap=("Quant.xdl", "high_clip ? 127 : low_clip ? 128 : slice(rounded, 7, 0)",
                  "slice(rounded, 7, 0)", (144, "after", "out_value", 127, 66)))
        return Project(project.INPUTS, project.OUTPUTS, ARRAY, observations(corpus()[0]),
                       tests, observations(corpus(quick=True)[0]))
    if top == "RoundRobinTx":
        paths = uart.SOURCES
        rows = [(i, a, b) for i, b, a in uart.vectors(3)]
        tests = {name: ("Grant.xdl", old, new, (n, "after", pin, rows[n-1][1][pin], value))
                 for name, (old, new, n, pin, value) in uart.FAULTS.items()}
        case = Project(uart.INPUTS, uart.OUTPUTS, hierarchy(3), rows, tests)
    elif top == "Fft4":
        paths = fft.SOURCES
        tests = {name: fft.FAULTS[name] for name in ("truncate", "wrap")}
        case = Project(fft.INPUTS, fft.OUTPUTS, fft.GRAPH, fft.suite()[0], tests)
    elif top == "Fabric":
        paths = [noc.DESIGN / f"{name}.xdl" for name in noc.GRAPH]
        module, *edit = noc.FAULTS["fixed"]
        tests = dict(fixed=(module + ".xdl", *edit),
                     stale=("Slot.xdl", "full ? stored : 0", "stored", (6, "after", "item1", 0, 1041)))
        case = Project(*noc.Fabric.ports, noc.GRAPH, observations(fabric()), tests)
    elif top == "BufferedRle":
        spec = buffered.spec(3)
        paths = spec.SOURCES
        changes = dict(advance_blocked=buffered.EXTRA["advance_blocked"],
                       merge_frames=rle.FAULTS["merge_frames"][:3])
        tests = {k: (*v, buffered.DIFFERENCES[k][3]) for k, v in changes.items()}
        case = Project(spec.INPUTS, spec.OUTPUTS, spec.GRAPH, buffered.suite(3)[0], tests)
    else:
        raise ValueError(top)
    for path in paths:
        source = ROOT / path
        (work / source.name).write_bytes(source.read_bytes())
    return case
