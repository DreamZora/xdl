"""Caller-owned parameters, local policy and explicit module reuse."""
from pathlib import Path
from shutil import copyfile, copytree

HERE = Path(__file__).resolve().parent
POINTS = ((8, 12, 4), (7, 10, 4), (1, 1, 1), (6, 15, 3))
VARIANTS = ("explicit", "owner", "local", "module")
TOP = "observer.xum"
TIMER = "lib/blocks/timer.xum"
DECODER = "lib/blocks/decoder.xum"
BOUND = "common/blocks/bound.xum"


def stage(work, kind):
    scalar = kind in ("explicit", "owner")
    parent = HERE / kind if scalar else HERE
    copyfile(parent / TOP, work / TOP)
    copytree(HERE / ("scalar" if scalar else kind), work / "lib")
    if kind == "module":
        copytree(HERE / "common", work / "common")
        return ["lib", "common"]
    return ["lib"]


def changes(kind, joint):
    # Joint edits change the rounding rule. A timer-only change reserves
    # one additional tick at that caller without changing the shared rule.
    rule = ("$ceil_div(n, quantum)", "$ceil_div(n + 1, quantum)")
    if kind == "explicit":
        dims = "TA" if joint else "T"
        return [(TOP, f"$ceil_div({x}, Q)", f"$ceil_div({x} + 1, Q)") for x in dims]
    if kind == "owner":
        return [(TOP, *rule)] if joint else [(TOP, "boundary(T, Q)", "boundary(T + 1, Q)")]
    if kind == "local":
        return [(name, *rule) for name in ((TIMER, DECODER) if joint else (TIMER,))]
    if kind == "module":
        return [(BOUND, *rule)] if joint else [(TIMER, "[N = N,", "[N = N + 1,")]
    raise ValueError(kind)


def caller(kind, point, policy=None):
    t, a, q = point
    params = dict(T=t, A=a, Q=q)
    if kind == "explicit":
        # Derive external controls independently of the oracle's multiples search.
        params["PERIOD"] = ((t + (policy is not None) + q - 1) // q) * q
        params["CAPACITY"] = ((a + (policy == "joint") + q - 1) // q) * q
    return params
