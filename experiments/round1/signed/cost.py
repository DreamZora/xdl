"""Measure just the optional adapters in this process. No compiler or simulation."""
import json
from time import perf_counter_ns

from . import check, fragments
from .quant import fir_fragments, fixed_variant

if __name__ == "__main__":
    tasks = {
        "signed": lambda: check(fragments()),
        "fir": lambda: check(fir_fragments()),
        "nearest": lambda: fixed_variant("nearest"),
        "saturate": lambda: fixed_variant("saturate"),
    }
    expected = {name: run() for name, run in tasks.items()}
    samples = {name: [] for name in tasks}
    order = list(tasks)
    for _ in range(101):
        for name in order:
            start = perf_counter_ns()
            result = tasks[name]()
            samples[name].append(perf_counter_ns() - start)
            if result != expected[name]:
                raise ValueError(name)
        order = order[1:] + order[:1]
    print(json.dumps(samples, sort_keys=True))
