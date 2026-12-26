"""Time only the host adapters and source checks. No simulator or compiler here."""
import json
import platform
from time import perf_counter_ns

from ...stage7d.interactive import percentiles
from .compare import compare
from .probe import source


def sample():
    stages = {"static": lambda: source("static"), "dynamic": lambda: source("dynamic"),
              "tree": lambda: source("tree"), "match": compare}
    expected = {name: run() for name, run in stages.items()}
    times = {name: [] for name in stages}
    for i in range(101):
        order = list(stages)
        offset = i % len(order)
        for name in order[offset:] + order[:offset]:
            start = perf_counter_ns()
            value = stages[name]()
            times[name].append(perf_counter_ns() - start)
            if value != expected[name]:
                raise ValueError(f"{name} source drift on round {i+1}")
    return dict(python=platform.python_version(), machine=platform.machine(), ns=times,
                p50_p95_ns={name: percentiles(samples) for name, samples in times.items()})


if __name__ == "__main__":
    print(json.dumps(sample(), indent=2))
