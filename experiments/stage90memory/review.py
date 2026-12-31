"""Verify snapshots and independent expectations for the untimed Capture workload."""
import argparse
from functools import cache
from hashlib import sha256
import json
from pathlib import Path

from xumi_tools.coverage import require, unique
from ..stage90resident import STEPS, diagnostic_digest, expected, fingerprint
from ..stage90reuse import PROGRAM, WORKSPACE, tree
from . import BLOCK, HERE, ROUNDS


@cache
def expected_hashes(rounds):
    # The last ordinary round of this replay has the same messages as the
    # 90c wake round, with no extra injected compiler failure.
    trace = "".join(fingerprint(expected(name)) for name in STEPS[1:])
    return diagnostic_digest(rounds - 1, {}), sha256((trace * rounds).encode()).hexdigest()


def check(data, mode):
    rounds = ROUNDS[mode]
    points = list(range(0, rounds + 1, BLOCK))
    require(data["mode"] == mode and data["rounds"] == rounds and data["cpu"] in (4, 5)
            and data["program"] == PROGRAM and data["workspace"] == tree(WORKSPACE), "inputs")
    require((data["diagnostics"], data["executions"]) == expected_hashes(rounds), "behavior")
    rows = data["samples"]
    require([r["round"] for r in rows] == points, "missing memory sample")
    require(rows[0]["server"]["pid"] != rows[0]["compiler"]["pid"], "aliased PIDs")
    stats = {}
    for name in ("server", "compiler"):
        records = [r[name] for r in rows]
        for row in records:
            require(all(type(n) is int and n >= 0 for n in row.values()) and
                    row["pid"] == records[0]["pid"] > 0 and 0 < row["private"] <=
                    row["pss"] <= row["rss"] and row["swap"] >= 0, "resident process")
        sizes = [p["private"] for p in records]
        stats[name] = dict(private_kib=sizes, first_growth=sizes[4] - sizes[1],
                           after_404=sizes[-1] - sizes[4],
                           last_half_range=[min(sizes[len(sizes)//2:]), max(sizes[len(sizes)//2:])])
    if mode == "plain":
        require(not data["log"], "instrumented baseline")
        return stats
    log = data["log"]
    require([r["round"] for r in log] == points, "missing instrumented sample")
    previous = [0] * 3
    for row in log:
        i = row["round"]
        require(row["calls"] == dict(edits=i*3, workspaces=i*3, units=i*43)
                and row["open"] == 3 and row["groups"] == 1 and row["failures"] == 0,
                "incomplete checks")
        require(all(type(n) is int and n >= prev for n, prev in
                    zip(row["gc"], previous, strict=True)), "GC counters")
        previous = row["gc"]
        require(row["old"] == row["remaining"] == 0, "retained document or workspace")
        if mode == "trace":
            sizes = [size for path, line, count, size in row["top"] if path and line and count]
            require(len(sizes) == len(row["top"]) > 0 and sizes == sorted(sizes, reverse=True)
                    and 0 < row["current"] <= row["peak"], "allocation snapshot")
        else:
            require(row["documents"] == row["projects"] == 3 and row["workspaces"] == 0
                    and type(row["visits"]) is int and row["visits"] >= 0, "live objects")
            if mode == "flat":
                require(row["visits"] == 0, "closure survived replacement")
    stats["gc_delta"] = [n - p for n, p in zip(log[-1]["gc"], log[0]["gc"], strict=True)]
    if mode == "trace":
        stats["current"] = [r["current"] for r in log]
        stats["visit_line_bytes"] = [next((size for path, line, _, size in r["top"]
                                          if path == "project/manifest.py" and line == 119), None)
                                     for r in log]
    else:
        stats["visits"] = [r["visits"] for r in log]
    return stats


def review(directory):
    result = {}
    identity = None
    for mode in ROUNDS:
        data = json.loads((directory / f"{mode}.json").read_bytes(), object_pairs_hook=unique)
        inputs = (data["python"], data["system"], data["sources"])
        require(identity is None or identity == inputs, "changed code or machine")
        identity = inputs
        result[mode] = check(data, mode)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", nargs="?", type=Path, default=HERE / "rc2")
    print(json.dumps(review(parser.parse_args().directory)))
