"""Audit the initial, independent-file and byte-identical control windows separately."""
from pathlib import Path

from ..f62verify import identities
from ..f62verify.initial import HERE as INITIAL, MANIFEST
from ..f62verify.report import result, review
from ..patch_release import COMPILER, digest, encode, require
from ..patch_matrix import HERE as MATRIX
from ..release_perf import BASE
from ..stage83legacy import read

HERE = Path(__file__).resolve().parent


def limits(one):
    long = [p["long"] for p in one["points"].values() if "long" in p]
    changes = {k: [v[k]["delta_pct"] for v in long] for k in ("cpu", "wall")}
    times = {k: one["points"][k]["wall_p95_ns"] for k in one["p95"]}
    return dict(requests=one["requests"], observations=one["observations"],
                tail=times, peaks=one["peaks"], repeated=one["repeated"],
                long_slower=one["long_slower"], long_not_faster=one["long_not_faster"],
                long_range={k: [min(v), max(v)] for k, v in changes.items()})


def complete(root=HERE):
    jit = read(MATRIX / "results.json")["hashes"]["jit"]
    require(digest((INITIAL / "manifest.json").read_bytes()) == MANIFEST, "initial measurement changed")
    first = review(INITIAL, COMPILER, jit)["current"]
    separate = review(root / "release", COMPILER, jit)
    mix = root / "control/mixed.json.gz"
    ids = dict(identities(COMPILER, jit), fast=BASE)
    require(read(root / "control/manifest.json") == dict(
        files={mix.name: digest(mix.read_bytes())}, programs=ids, version="same"), "wrong control")
    control = result(read(mix), ids)
    actual = separate["current"]
    ordered = [run["intervals"][str(core)] for run in (first, actual, control) for core in (10, 12)]
    require(all(a["end_ns"] < b["start_ns"] for a, b in zip(ordered, ordered[1:])), "overlap")
    return dict(initial=limits(first), independent=limits(actual), identical=limits(control),
                same_positions=sorted(set(first["p95"]) & set(actual["p95"])),
                independent_comparison=separate["comparison"])


if __name__ == "__main__":
    print(encode(complete()).decode(), end="")
