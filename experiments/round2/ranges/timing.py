"""Decode the same four serialized graphs with and without emitting diagnostics."""
import gc
import math
import platform
import time
import tracemalloc

from .runner import graphs
from .trials import analyze


def summarize(rows):
    result = {}
    for key in ("decode", "check"):
        values = sorted(r[key] for r in rows)
        result[key] = {f"p{p}_ns": values[math.ceil(len(rows)*p/100)-1] for p in (50, 95)}
    return result


def measure(raw, expected, pairs):
    def once(mode):
        start = time.perf_counter_ns()
        design = graphs(raw)
        diagnoses = analyze(design) if mode == "check" else None
        elapsed = time.perf_counter_ns() - start
        if mode == "check" and diagnoses != expected:
            raise ValueError("inconsistent diagnostics")
        return elapsed

    modes = ("decode", "check")
    for mode in modes:
        once(mode)
    rows = []
    for i in range(pairs):
        order = modes[::-1] if i % 2 else modes
        rows.append(dict(first=order[0], **{key: once(key) for key in order}))
    peaks = {}
    for mode in modes:
        gc.collect()
        tracemalloc.start()
        try:
            once(mode)
            peaks[mode] = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    return dict(platform=platform.platform(), python=platform.python_version(),
                pairs=rows, summary=summarize(rows), peak_traced_bytes=peaks)
