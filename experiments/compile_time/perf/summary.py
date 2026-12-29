"""Read the two complete runs, preserve controls and print timing excursions."""
import json
from statistics import median
from . import HERE, cases
from .measure import ORDERS, METRICS, COMPARISONS, ROLES, require

PHASES = tuple(step["name"] for step in cases(False))


def audit(window):
    data = json.loads(window.read_bytes())
    require(tuple(data["units"]) == METRICS and len(data["cpu"]) == 1, window)
    require(tuple(data["samples"]) == COMPARISONS, window)
    require(0 <= data["load_start"] < 12 and data["load_end"] >= 0, window)
    for group in data["samples"].values():
        for order, row in zip(ORDERS, group, strict=True):
            require(tuple(row) == order, "role order changed")
            for execution in row.values():
                require(tuple(execution) == PHASES, "incomplete execution")
                for metrics in execution.values():
                    require(len(metrics) == len(METRICS) and
                            all(type(v) is int and v >= 0 for v in metrics), metrics)
                    require(metrics[0] > 0 and metrics[-1] > 0, metrics)
    return data


def table(data):
    for label, samples in data["samples"].items():
        for phase in PHASES:
            for i, metric in enumerate(METRICS):
                scale = 1 if metric == "peak_kib" else 1000
                stats = {}
                for role in ROLES:
                    values = sorted(group[role][phase][i] for group in samples)
                    stats[role] = (median(values)/scale, values[96]/scale)
                base = max(stats[role][1] for role in ("base", "control"))
                yield label, phase, metric, stats, 100 * (stats["test"][1]/base - 1)


def main():
    paths = sorted(HERE.glob("window*.json"))
    require(len(paths) == 2, "expected two windows")
    for path in paths:
        data = audit(path)
        print(f'CPU {data["cpu"][0]} P50/P95 µs or KiB: baseline, control, candidate, P95 delta')
        for label, phase, metric, values, delta in table(data):
            pair = [f"{p50:.3f}/{p95:.3f}" for p50, p95 in values.values()]
            print(label, phase, metric, *pair, f"{delta:+.2f}%")


if __name__ == "__main__":
    main()
