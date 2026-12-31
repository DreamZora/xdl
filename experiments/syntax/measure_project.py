"""Compare clean and incremental specialization plus RTL emission on the same edits."""

from random import Random
from statistics import median
from time import perf_counter_ns

from .project import Project
from .verify_rtl import ROOT


ROUNDS = 101


def snapshots():
    base = {file: (ROOT / file).read_text() for file in (
        "examples/hierarchy/Pair.xum", "examples/hierarchy/Lane.xum", "examples/counter/next.xum"
    )}
    top, _, leaf = base
    swap = base[top].replace("run = en_a", "run = !en_a")
    step = base[leaf].replace("count +% 1", "count +% 2")
    if step == base[leaf] or swap == base[top]:
        raise ValueError("benchmark edits no longer match examples")
    yield "unchanged", (base, {}), 0
    yield "change enable", (base | {top: swap}, {}), 1
    yield "change W", (base, {"W": 16}), 3
    yield "change leaf", (base | {leaf: step}, {}), 5


def timed(project, task):
    sources, params = task
    start = perf_counter_ns()
    build = project.build(sources, "Pair", params)
    rtl = build.rtl()
    elapsed = perf_counter_ns() - start
    return elapsed, rtl, build


def main():
    edits = list(snapshots())
    initial = edits[0][1]
    rng = Random(42)
    print(f"Median project build + RTL in microseconds, {ROUNDS} paired rounds")
    for label, edit, expected in edits:
        clean, warm = [], []
        project = Project()
        timed(project, initial)
        timed(project, edit)
        for _ in range(ROUNDS):
            # Restore the same previous successful snapshot before each edit.
            timed(project, initial)
            fresh = Project()
            if rng.randrange(2):
                cold_ns, reference, cold = timed(fresh, edit)
                hot_ns, output, hot = timed(project, edit)
            else:
                hot_ns, output, hot = timed(project, edit)
                cold_ns, reference, cold = timed(fresh, edit)
            if reference != output or cold.ir() != hot.ir():
                raise AssertionError(f"{label}: incremental result differs")
            if len(hot.rebuilt) != expected or len(hot.definitions) != 5:
                raise AssertionError(f"{label}: unexpected rebuilt definitions {hot.rebuilt}")
            clean.append(cold_ns)
            warm.append(hot_ns)
        print(f"{label}: clean {median(clean)/1000:.1f}, warm {median(warm)/1000:.1f}, "
              f"rebuilt {expected}/5")


if __name__ == "__main__":
    main()
