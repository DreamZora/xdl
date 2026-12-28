"""Local reuse of combinational dependency summaries on unchanged definitions."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
PATCH = HERE / 'cones.patch'
CHANGES = ('src/project.rs', 'src/project/connections.rs')

ROUNDS = 102
CPUS = (10, 12)
LABELS = "ARB"
EDITS = ("leaf", "port", "image", "leaf_back", "port_back", "image_back")


def schedule(cpu):
    from itertools import permutations
    from ..stage86edits import STEPS

    orders = tuple(permutations(LABELS))
    yield 0, "initial", LABELS if cpu == CPUS[0] else LABELS[::-1]
    for i in range(1, ROUNDS + 1):
        for j, step in enumerate(STEPS):
            order = orders[(i+j) % len(orders)]
            yield i, step, order if cpu == CPUS[0] else order[::-1]
