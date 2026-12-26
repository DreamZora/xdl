"""Print raw nanoseconds for independent, already materialized interface tasks."""
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...baselines import fixed, rle
from ...mcu import generate
from .trial import expand, lower, streams


def samples(run, reference):
    ns = []
    for _ in range(101):
        start = perf_counter_ns()
        actual = run()
        ns.append(perf_counter_ns() - start)
        if actual != reference:
            raise ValueError("unstable expansion")
    order = sorted(ns)
    return dict(p50=order[50], p95=order[95], ns=ns)


def main():
    result = {"python": platform.python_version(), "host": platform.machine()}
    for profile in generate.PROFILES:
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            generate.materialize(work, profile)
            lines, digest = lower(work, profile)
            body = expand(work, profile)
            result[profile] = dict(lines=lines, sha256=digest, bytes_expanded=len(body),
                                   **samples(lambda: expand(work, profile), body))
    for spec in (fixed, rle):
        links = streams(spec)
        result[Path(spec.SOURCES[0]).stem] = dict(fields=sum(map(len, links)),
                                                 **samples(lambda: streams(spec), links))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
