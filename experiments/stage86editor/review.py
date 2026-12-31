"""Recheck source and compiler identity, each notification and all event fingerprints."""
from collections import Counter
import re

from xumi_tools.coverage import decode, require
from ..stage86accept.__main__ import UNIT_TRAVERSAL
from ..stage86edits import RC2
from ..stage90resident import fingerprint
from ..stage90reuse import tree
from . import (HERE, LEAF, ORIGINAL, PIPE, SCOPE, TOP, expected_trace, fault, source_id, steps,
               verify_diagnostic, verify_notices)

RESULTS = HERE / "results.json"
PROGRAMS = {"rc2": RC2, **{
    label: decode((HERE.parent / name / "build.json").read_bytes())["compiler"]
    for label, name in (("86e", "stage86session"), ("86f", "stage86first"))}}
DEFINITIONS = ["basic$ops$$Add", "common$math$$Leaf", "common$math$$Sum", "Lower", "Upper",
               "common$pack$$Join", "PipeAdd"]


def review(report):
    shared = report["shared"]
    require(report["programs"] == PROGRAMS and shared["sources"] == tree(PIPE) and
            shared["tools"] == UNIT_TRAVERSAL, "compiler, source or tools mismatch")
    req = shared["request"]
    require(req["top"] == TOP and req["libs"] == ["high/Upper.xdl", "low/Lower.xdl"]
            and req["libraries"] == {"basic.ops": "normal/ops.xdl", "common.math": "lib/math.xdl",
                                     "common.pack": "lib/pack.xdl"}
            and req["events"] == "events.jsonl" and req["timing"] == ["io.xdlt"], "inputs")
    original_lock = shared["sources"]["xdl.lock"]
    counts = Counter()
    saved = {}
    for row, (name, _, _, leaf, timing, versions) in zip(shared["history"], steps(), strict=True):
        require(row["name"] == name and row["inputs"] == source_id(leaf, timing), "edit order")
        issue = fault(leaf, timing)
        verify_notices(row["notices"], versions, issue)
        result = row["project"]
        guard = "E_IMPORT" if leaf == SCOPE else "E_LOCK" if leaf != ORIGINAL else None
        require(result["guard"] == guard, "old lock")
        if guard == "E_LOCK":
            counts["stale_lock"] += 1
        if issue:
            counts[issue[0]] += 1
            require(result["lock"] == original_lock, "failed write published lock")
            if leaf == SCOPE:
                require("unbound library common.pack" in result["rejection"], "scope leaked")
            else:
                verify_diagnostic(row["error"], row["notices"], issue)
                require(row["live"] == row["saved"] and "artifacts" not in row
                        and result["rejection"]["code"] == issue[0], "different first failure")
                continue
        else:
            require("rejection" not in result and (result["lock"] == original_lock) ==
                    (leaf == ORIGINAL), "unlocked dependency")
            counts["accepted"] += 1
        require(row["trace"] == fingerprint(expected_trace(leaf)), "wrong event sequence")
        require(set(row["artifacts"]) == set(req["emit"]) and
                all(re.fullmatch("[0-9a-f]{64}", value) for value in row["artifacts"].values()),
                "missing artifact")
        require(saved.setdefault((leaf, timing), row["saved"]) == row["saved"], "stale undo")
        cache = row["cache"]
        rebuilt = DEFINITIONS[1:5] + ["PipeAdd"]
        if name == "initial":
            rebuilt = DEFINITIONS
        elif name in ("repeat", "undo_timing", "repeat_original"):
            rebuilt = []
        require(cache == dict(rebuilt=rebuilt, reused=[d for d in DEFINITIONS if d not in rebuilt],
                              plan_reused=not rebuilt, timing_rebound=bool(rebuilt) or
                              name == "undo_timing"), "wrong invalidation")
    require(report["checks"] == dict.fromkeys(PROGRAMS, fingerprint(shared)), "programs disagree")
    return dict(counts)
