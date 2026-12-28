"""Recalculate sensitivity from stage 77 observations without rerunning a compiler."""
import argparse
import gzip
import json
from math import sqrt
from pathlib import Path
from statistics import median

from ..stage74.focus import elapsed, summarize
from ..stage74.report import require, validate
from ..stage74edits.report import check

ROOT = Path(__file__).resolve().parents[1]
RISK = (("n4b", "dual_checked"), ("r6c", "four_checked"), ("r8", "kernel"), ("r8", "session"))


def pct(value):
    return round(100 * (value - 1), 3)


def inspect(samples, key):
    """Retain each round's actual order. Never pool across machines or campaigns."""
    rows = []
    for i in range(7):
        triple = samples[3*i:3*i+3]
        order = [s["label"] for s in triple]
        require(len(triple) == 3 and set(order) == {"base", "test", "repeat"}
                and all(s["round"] == i+1 for s in triple), "missing triplet")
        values = {s["label"]: elapsed(s["values"], key) for s in triple}
        a, b, c = (values[k] for k in ("base", "test", "repeat"))
        require(min(a, b, c) > 0, "invalid measurements")
        rows.append((b/a, b/c, b/sqrt(a*c), order.index("test") < order.index("base")))
    first = [v for v, _, _, early in rows if early]
    last = [v for v, _, _, early in rows if not early]
    levels = [pct(median([v for i, (v, _, _, _) in enumerate(rows) if i != omit]))
              for omit in range(7)]
    base, other, center, _ = zip(*rows, strict=True)
    return dict(base=pct(median(base)), repeat=pct(median(other)), centered=pct(median(center)),
                slower_than_both=sum(min(a, b) > 1 for a, b, *_ in rows),
                faster_than_both=sum(max(a, b) < 1 for a, b, *_ in rows),
                before=pct(median(first)), before_count=len(first), after=pct(median(last)),
                leave_one_out=[min(levels), max(levels)])


def review():
    rc = ROOT / "stage74/rc"
    initial = json.loads(gzip.decompress((rc/"runs.json.gz").read_bytes()))
    table = validate(initial)
    follow = json.loads(gzip.decompress((rc/"focus.json.gz").read_bytes()))
    require(follow["tools"] == initial["tools"] and follow["summary"] == summarize(table, follow["runs"]),
            "incompatible follow-up")
    result = {}
    for name, key in RISK:
        rows = initial["cases"][name]["samples"]
        require(len(rows) == len(follow["runs"][name]) == 21, "wrong number of trials")
        result[name+"/"+key] = dict(main=inspect(rows, key), follow=inspect(follow["runs"][name], key))
    edits = {}
    base, test = (initial["tools"][k]["compiler"] for k in ("base", "test"))
    for phase in ("", "recheck", "aux"):
        ref, target = (check(ROOT / "stage74edits" / k / phase) for k in ("rc-repeat", "rc"))
        require(ref["compilers"] == dict(reference=base, candidate=base)
                and target["compilers"] == dict(reference=base, candidate=test)
                and ref["rounds"] == target["rounds"] == 101, "changed program or edits")
        outside, flagged = [], []
        for key, case in target["cases"].items():
            metric = case["checked_ns"]
            noise = ref["cases"][key]["checked_ns"]["paired_median_abs_change"]
            if abs(metric["paired_median_ratio"]-1) > noise:
                outside.append(key)
            if metric["review"]:
                flagged.append(key)
        edits[phase or "main"] = dict(cases=len(target["cases"]), beyond_repeat=outside,
                                      tail_review=flagged)
    return dict(tools=initial["tools"], timings=result, edits=edits)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", type=Path)
    args = parser.parse_args()
    answer = review()
    if args.check:
        require(json.loads(args.check.read_bytes()) == answer, "archive changed")
        print("Verified four risks and three paired edit campaigns")
    else:
        print(json.dumps(answer, indent=2, sort_keys=True))
