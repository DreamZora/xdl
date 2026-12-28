"""Frozen R6c/N4b feedback schedule and exclusive phases for the RC2 diagnostic."""
from itertools import permutations
from pathlib import Path

from ..stage86edits import STEPS, schedule

HERE = Path(__file__).resolve().parent
COMMIT = "4332b874a9a8b9724f97278b780ccf854312d108464c30277e9e77d2f0190d11"
LABELS = ("rc2", "repeat", "probe")
GROUPS = {
    "inputs": ("request", "read", "select", "aliases", "index"),
    "build": ("walk", "timing", "publish"),
    "model": ("expand", "program", "state"),
    "vectors": ("decode", "compare"),
    "execute": ("step",),
    "output": ("render", "encode", "reply"),
}
PHASES = tuple(p for group in GROUPS.values() for p in group)


def ordered(rounds):
    """Every block of six rounds covers all label orders at each step and mode."""
    orders = list(permutations(LABELS))
    for i, step, mode in schedule(rounds):
        shift = 2 * STEPS.index(step) + (mode == "hot") if i else 0
        yield i, step, mode, orders[(i + shift) % len(orders)]
