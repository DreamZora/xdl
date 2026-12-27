"""Deliberate false passes. Keep broken runs separate from the accepted inventory."""
from . import CORNERS, DROPPED, FAST, SLOW, TYP, inventory, require
from .analysis import native, summarize
from .measure import parse


def reject(call, expected):
    try:
        call()
    except ValueError as err:
        require(expected in str(err), f"unexpected diagnostic: {str(err)[:200]}")
        return str(err)
    raise ValueError(f"silently accepted {expected}")


def read_log(path, item, mapping, *, mode=None, data=None):
    return parse(path.read_text() if data is None else data, item["token"], mapping["aliases"],
                 mode or item["mode"], item["bindings"], item["queries"])


def probes(collect, tables, grid, folder, mapping, runs):
    bad = {}
    # A view with a single missing min delay still reaches every endpoint.
    absent = collect("peripheral", "missing_hold", {FAST: FAST}, omit=True)[FAST]
    fast = {k[2:]: v for k, v in grid.items() if k[:2] == ("peripheral", FAST)}
    require(absent == {k: v for k, v in fast.items() if k != DROPPED}, "unexpected omitted path")
    broken = [(k, p) for k, p in grid.items() if k[:2] != ("peripheral", FAST)]
    broken += [(("peripheral", FAST, *k), p) for k, p in absent.items()]
    bad["missing_hold"] = dict(result=summarize(absent), missing=DROPPED,
                               rejected=reject(lambda: inventory(broken), "missing 1,"))

    # Exactly the same files and corner labels, with the fast and slow
    # libraries assigned to one another's labels. Worst-only queries hide it.
    swap = {FAST: SLOW, TYP: TYP, SLOW: FAST}
    for mode in ("speed", "peripheral"):
        wrong = collect(mode, mode+"-swapped", swap)
        moved = {}
        for c, actual in swap.items():
            require(len(wrong[c]) == 82, "incomplete swap")
            moved[c] = sum(p.slack < 0 for p in wrong[c].values())
            for key, point in wrong[c].items():
                ref = tables[(mode, actual, *key)]
                require(point._replace(corner=actual) == ref, "library swap did not isolate the error")
                worst = min(tables[(mode, x, *key)].slack for x in CORNERS)
                require(wrong["worst"][key].slack == worst, "swapped envelope changed")
        bad[mode+"_swapped"] = dict(violations=moved, same_worst_slacks=82,
                                     rejected=reject(lambda: native(mode, tables, wrong), "disagreement"))

    # Same frequency and cells as the peripheral mode. A valid control SDC
    # is still the wrong contract and hides every fast-corner output failure.
    other = collect("control", "wrong_budget", {FAST: FAST})[FAST]
    changed = sorted(k for k in fast if fast[k] != other[k])
    require(len(changed) == 5 and all(other[k].slack > 0 > fast[k].slack for k in changed),
            "wrong-mode false pass not reproduced")
    item = runs["wrong_budget"]
    log = folder / "wrong_budget.log"
    bad["wrong_budget"] = dict(hidden=changed, observed=len(other), rejected=reject(
        lambda: read_log(log, item, mapping, mode="peripheral"), "wrong output budget"))
    bad["truncated"] = reject(
        lambda: read_log(log, item, mapping, data=log.read_text().split("DONE ")[0]), "identity")
    bad["stale_mode"] = reject(
        lambda: read_log(log, runs["peripheral-fast"], mapping), "identity")
    merged = omissions(grid)
    return {**bad, **merged}


def omissions(grid):
    gaps = {("speed", SLOW), ("peripheral", FAST)}
    safe = {k: p for k, p in grid.items() if k[:2] not in gaps}
    require(len(safe) == 328 and min(v.slack for v in safe.values()) > 0, "remaining views must all pass")
    flat = {key[2:] for key in safe}
    require(len(flat) == 82, "omission should hide behind a complete per-key union")
    duplicate = list(safe.items()) + [(k, p) for k, p in safe.items() if k[1] == TYP]
    require(len(duplicate) == len(grid), "same-size duplicate test changed count")
    return dict(dropped_views=dict(observed=len(safe), remaining_pairs_with_kind=len(flat),
                                   worst_fs=min(v.slack for v in safe.values()),
                                   rejected=reject(lambda: inventory(safe.items()), "missing 164,")),
                duplicate=dict(count=len(duplicate), rejected=reject(lambda: inventory(duplicate), "duplicate")))
