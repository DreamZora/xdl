"""Frozen inputs and first differences. Reproduce the old monitor before testing replacements."""
import argparse
from pathlib import Path

from ..baselines import runner
from ..conv import faults, oracle
from ..evidence import snapshot
from ..round1.monitor.__main__ import IRQ_FAULTS
from ..round3.batches import oracle as batch
from ..round3.batches.__main__ import monitor_test
from ..stage8b.storage.oracle import Case


# The original public corpus shared by the 12f and 17 comparisons.
REVISION = "f3d6050d0f0369d1655c389e30b4f0bc345d7183032d3c885501185f158b136d"

# The first four concern observable writeback behavior. The fifth changes only
# an input of the multiplier. No inference from the write stream can detect it.
WRITEBACK = {
    "overwrite": (125, "after", "out_sum", 4294932415, 3448),
    "no_reservation": (226, "after", "ready_in", 0, 1),
    "late_address": (2223, "after", "out_addr", 174, 175),
    "early_finish": (2224, "after", "finished", 0, 1),
    "tail_k": (107, "after", "a_tile", 801280122417227169795929605172053172,
               137711763709308542749117422091456693428),
}
RAM = Case("read_new", 8, 3)
RAM_SITE = "wdata, we, mask"
# Replacement, observed value and known mask at event 6, lost/gained/changed
# masks at that point, and the later first difference seen by default --events.
RAM_FAULTS = {
    "flip": ("wdata ^ 1, we, mask", (84, 85), (0, 0, 1), (8, "after", "q", 255, 254)),
    "lose": ("wdata, we, mask & 254", (84, 84), (1, 0, 0), (8, "after", "q", 255, None)),
    "gain": ("wdata, we, mask | 2", (87, 87), (0, 2, 0), (9, "after", "q", 170, 168)),
}


def project(work, binary, spec):
    with snapshot(REVISION, *spec.SOURCES) as root:
        return runner.project(work, binary, spec, source_root=root)


def ram_source():
    with snapshot(REVISION, "examples/storage/ram.xdl") as root:
        return RAM.source(root / "examples/storage", suffix=".xdl")


def conv_rows(short):
    rows, _ = oracle.corpus(quick=short)
    if len(rows) != (2236 if short else 6770):
        raise ValueError("writeback corpus changed")
    return [(row["inputs"], row["after"], row["before"]) for row in rows]


def conv_mutations():
    for name, expected in WRITEBACK.items():
        module, old, new = faults.MUTATIONS[name]
        yield name, (f"{module}.xdl", old, new, expected)


def irq_mutations():
    for name, (file, old, new, key) in IRQ_FAULTS.items():
        # The old assertion checks mutual exclusion only on pre-edge traps.
        if name == "overlap":
            key = (36, "after", "retire", 0, 1)
        yield name, (file, old, new, key)


def legacy(compiler):
    rows = list(batch.frames())
    if len(rows) != 685 or len(batch.FAULTS) != 8:
        raise ValueError("batch corpus changed")
    with snapshot(REVISION, *batch.SOURCES) as root:
        report = monitor_test(compiler, rows, source_root=root)
    return dict(sticky_false_positive=report["direct"]["key"],
                pulse={k: v["pulse"] and v["pulse"]["key"] for k, v in report["faults"].items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    print(legacy(parser.parse_args().compiler.resolve(strict=True)))
