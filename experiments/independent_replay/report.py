"""Audit the initial, independent-file and byte-identical control windows separately."""
from pathlib import Path

from ..f62verify import SEVEN, comparisons, identities
from ..f62verify.initial import HERE as INITIAL, MANIFEST, COMPILER as PRE, ORC
from ..f62verify.report import result, review
from . import writes
from ..patch_release import COMPILER, digest, encode, require
from ..patch_matrix import HERE as MATRIX
from ..release_perf import BASE
from ..stage83legacy import read

HERE = Path(__file__).resolve().parent
BLOCKS = ("release", "second", "third")


def limits(one):
    long = [p["long"] for p in one["points"].values() if "long" in p]
    changes = {k: [v[k]["delta_pct"] for v in long] for k in ("cpu", "wall")}
    times = {k: one["points"][k]["wall_p95_ns"] for k in one["p95"]}
    return dict(requests=one["requests"], observations=one["observations"],
                tail=times, peaks=one["peaks"], repeated=one["repeated"],
                long_slower=one["long_slower"], long_not_faster=one["long_not_faster"],
                long_range={k: [min(v), max(v)] for k, v in changes.items()})


def aggregate(runs, rows):
    require(len(runs) == len(rows) == 3, "three independent blocks required")
    points = comparisons([r for block in rows for r in block])
    require(len(points) == 70 and all(len(sample) == 3060 for sample in rows), "wrong coverage")
    counts = {k: sum(k in item["p95"] for item in runs) for k in points}
    tail = [k for k, v in points.items() if v["p95_risk"]]
    peaks = [k for k, v in points.items() if v["peak_risk"]]
    return dict(per_position=306, rank=291, counts={k: n for k, n in counts.items() if n},
                multiple=[k for k, n in counts.items() if n > 1],
                every=[k for k, n in counts.items() if n == 3], tail=tail, peaks=peaks,
                original={k: points[k]["wall_p95_ns"] for k in SEVEN},
                points=points)


def complete(root=HERE):
    jit = read(MATRIX / "results.json")["hashes"]["jit"]
    require(digest((INITIAL / "manifest.json").read_bytes()) == MANIFEST, "initial measurement changed")
    first = review(INITIAL, PRE, ORC)
    runs = [review(root / name, PRE, ORC)["current"] for name in BLOCKS]
    checked = [review(root / "fixed" / name, COMPILER, jit) for name in BLOCKS]
    fixed = [row["current"] for row in checked]
    writes.audit(read(root / "writes.json"))
    mix = root / "control/mixed.json.gz"
    ids = dict(identities(PRE, ORC), fast=BASE)
    require(read(root / "control/manifest.json") == dict(
        files={mix.name: digest(mix.read_bytes())}, programs=ids, version="same"), "wrong control")
    control = result(read(mix), ids)
    ordered = [run["intervals"][str(core)] for run in (first["current"], runs[0], control, *runs[1:], *fixed)
               for core in (10, 12)]
    require(all(a["end_ns"] < b["start_ns"] for a, b in zip(ordered, ordered[1:])), "overlap")
    samples = [read(root / name / "mixed.json.gz")["samples"] for name in BLOCKS]
    fixed_rows = [read(root / "fixed" / name / "mixed.json.gz")["samples"] for name in BLOCKS]
    return dict(initial=limits(first["current"]), identical=limits(control),
                controls=checked[0]["controls"], pre_flush_comparison=first["comparison"],
                controls_per_run=[row["controls"] for row in checked],
                independent=dict(zip(BLOCKS, map(limits, runs), strict=True)),
                combined=aggregate(runs, samples),
                fixed=dict(zip(BLOCKS, map(limits, fixed), strict=True)),
                final=aggregate(fixed, fixed_rows))


if __name__ == "__main__":
    print(encode(complete()).decode(), end="")
