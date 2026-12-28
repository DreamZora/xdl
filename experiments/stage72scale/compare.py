"""Validate archive invariants and compare deterministic observables across reruns."""
import argparse
import json
from pathlib import Path

from .cases import LIMITS

NATIVE = {"r6c": (13, 2775), "n4b": (64, 7961), "r8": (22, 24001)}
SCALE = {"r6c_matrix": (24965, 61), "tree": (110365, 10),
         "n4b_poll": (6442, 105), "r8_handoff": (3565, 737)}


def require(ok, label):
    if not ok:
        raise ValueError(f"unexpected scale report: {label}")


def validate(report):
    require(report["native"].keys() == NATIVE.keys() and report["scale"].keys() == SCALE.keys(),
            "incomplete workloads")
    require(len(bytes.fromhex(report["compiler"])) == 32, "compiler identity")
    for suite, cases in (("native", NATIVE), ("scale", SCALE)):
        for name, (children, samples) in cases.items():
            row = report[suite][name]
            positive = row["success"] if suite == "scale" else row
            edits = row["edits"]
            shape, checked = positive["shape"], positive["checked"]
            require(shape["children"] == children and shape["definitions"] > 0
                    and shape["register_bits"] > 0 and shape["specializations"] >= shape["definitions"]
                    and shape["charged"] <= 1 << 20 and shape["names"] <= 64 << 20, name)
            require(checked["samples"] == samples and edits["fault"]["code"] == "E_MISMATCH", name)
            for cost in (checked, positive["ir"]):
                require(cost["peak_kib"] > 0 and cost["ns"] > 0 and cost["bytes"] > 0, name)
            repair = ("repair", "restore") if suite == "scale" else ("repair",)
            for step in repair:
                require(edits[step]["warm_ns"] > 0 and edits[step]["peak"] >= edits[step]["rss"] > 0
                        and edits[step]["rebuilt"] and not edits[step]["plan_reused"]
                        and all(edits[step][k] == edits["initial"][k]
                                for k in ("sv_sha256", "first_sha256")), name)
            if suite == "native":
                continue
            n, low, high, mismatch = LIMITS[name]
            fault = edits["fault"]["difference"]
            require((fault["index"], fault["phase"], fault["signal"]) == mismatch, name)
            require((row["largest"], row["rejected"]) == (n, n+1)
                    and shape["charged"] == low and row["guard"]["shape"]["charged"] == high
                    and row["guard"]["shape"]["names"] <= 64 << 20 and low <= 1 << 20 < high
                    and edits["overflow"]["code"] == "E_TARGET"
                    and "simulation expansion exceeds 1048576" in row["guard"]["refused"]["diagnostic"],
                    name)
            if name == "n4b_poll":
                require(("full" not in row) == report["quick"], "missing 99-slot replay")
                if not report["quick"]:
                    cost = row["full"]
                    require(cost["full"] and cost["samples"] == cost["input"]["samples"] == 8059
                            and cost["peak_kib"] > 0 and cost["status"] == "pass", name)
            if name == "r8_handoff":
                require(shape["naive_export_charge"] > 1 << 20, "missing CDC counterexample")


def observables(obj):
    if not isinstance(obj, dict):
        return obj
    timings = {"rss", "peak", "ns", "warm_ns", "cold_ns", "peak_kib", "per_second"}
    return {k: observables(v) for k, v in obj.items() if k not in timings}


def compare(a, b):
    validate(a)
    validate(b)
    for suite in ("native", "scale"):
        for name, row in a[suite].items():
            require(observables(row) == observables(b[suite][name]), f"{name} changed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("current", type=Path)
    args = parser.parse_args()
    a, b = (json.loads(p.read_text()) for p in (args.reference, args.current))
    compare(a, b)
    print("Matching inputs, cost model, outputs, diagnostics and recovery")
    print("reference", a["compiler"])
    print("current", b["compiler"])


if __name__ == "__main__":
    main()
