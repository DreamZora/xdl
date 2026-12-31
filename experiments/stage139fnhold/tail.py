"""Disentangle compiler work from waiting on resident width edits."""
import csv
from contextlib import ExitStack
from itertools import permutations
import os
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.stage74edits.measure import finish, launch, timeout
from experiments.stage78lang import require
from experiments.stage86edits.measure import sched
from .measure import cases, check


def main():
    require(len(os.sched_getaffinity(0)) == 1, "use taskset to select a single CPU")
    signal.signal(signal.SIGALRM, timeout)
    exe = Path(sys.argv[1]).resolve(strict=True)
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(("round", "position", "arm", "checked_ns", "cpu_ns", "wait_ns"))
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        sessions = {}
        for arm in ("original", "repeat", "generic"):
            root = Path(tmp) / arm
            root.mkdir()
            inputs = dict(cases(root, "original" if arm == "repeat" else arm))
            proc = stack.enter_context(launch(exe, root))
            path = root / "selector.xum"
            path.write_text(inputs["initial"][0])
            check(proc, inputs["initial"], False)
            sessions[arm] = (path, proc, inputs)
        order = list(permutations(sessions))
        for iteration in range(102):
            for i, arm in enumerate(order[iteration % len(order)]):
                path, proc, inputs = sessions[arm]
                cpu, wait = sched(proc)
                start = perf_counter_ns()
                path.write_text(inputs["width"][0])
                require(not check(proc, inputs["width"], False), "width edit reused a plan")
                elapsed = perf_counter_ns() - start
                end_cpu, end_wait = sched(proc)
                writer.writerow((iteration+1, i+1, arm, elapsed, end_cpu-cpu, end_wait-wait))
                for op in ("error", "repair", "restore"):
                    path.write_text(inputs[op][0])
                    check(proc, inputs[op], op == "error")
        for _, proc, _ in sessions.values():
            finish(proc, True)


if __name__ == "__main__":
    main()
