"""Inventory expectations independent of directory discovery in the user tool."""
import json
from pathlib import Path

from experiments.legacy_release import ROOT as V1, source as v1_source
from xumi_tools.catalog import bindings
from xumi_tools.project import digest
from ..stage13 import library

CATALOG = V1 / "xdl_tools/catalog/std.toml"
HERE = Path(__file__).resolve().parent
COUNTS = dict(arb=1, bits=2, cdc=1, coding=8, control=5, crossing=3, flow=2,
              math=6, memory=3, numeric=3, product=2, queues=5, storage=1, words=3)
CALLERS = {
    "experiments/stage48e/CircularMeter": ["words"],
    "experiments/stage48e/DispatchRing": ["words"],
    "examples/stage46h/Products": ["product"],
    "examples/stage46i/LineTap": ["memory"],
    "examples/stage46i/RouteLookup": ["memory"],
    "examples/std/MaskedPick": ["bits"],
    "examples/std/Quantize": ["numeric"],
    "examples/std/GrantPair": ["arb", "flow"],
    "examples/std/StoredFifo": ["flow", "storage"],
    "examples/std/LevelMonitor": ["cdc"],
    "experiments/stage46a/SampleTap": ["queues"],
    "experiments/stage46b/Select": ["coding"],
    "experiments/stage46c/BurstMonitor": ["control"],
    "experiments/stage46d/Butterfly8": ["math", "numeric"],
    "experiments/stage46e/SensorHub": ["crossing"],
}


def trace(caller):
    if caller.endswith("/LevelMonitor"):
        return "events", V1 / "examples/clocks/level.jsonl"
    return "samples", v1_source(caller+".jsonl")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def verify(report, *, rc1=False):
    def source(path):
        return library(V1 / path, "rc1" if rc1 else False)

    files = report["files"]
    public = report["signatures"]
    groups = bindings([CATALOG], [])
    # Only the regression enumerates files. The catalog takes explicit keys.
    inventory = {p.relative_to(V1).as_posix() for folder in ("stdlib/std", "stdlib/trial")
                 for p in (V1 / folder).rglob("*.xdl")}
    require(set(files) == inventory and report["map"] == digest(CATALOG), "incomplete source inventory")
    require(set(groups) == {"std."+k for k in COUNTS}, "incomplete logical keys")
    modules, hidden = {}, set()
    for path, row in files.items():
        require(row["sha256"] == digest(source(path)), f"{path}: changed source")
        key = row["key"]
        require(key in groups, f"unknown owner {key}")
        index = groups[key].relative_to(V1).as_posix()
        require(row["library"] == files[index]["name"], f"{path}: wrong owner")
        if path == index:
            require(row["kind"] == "library" and row["public"], f"{path}: expected library")
            continue
        name = row["name"]
        require(row["kind"] == "module" and name == Path(path).stem, f"wrong member {path}")
        identity = key+"."+name
        modules[identity] = path
        if not row["public"]:
            hidden.add(identity)
    require(hidden == {"std.coding.XPad64", "std.coding.XCount8",
                       "std.product.XProductByte", "std.product.XProductJoin"}, "private list changed")
    require(set(public) == modules.keys()-hidden, "private or missing signatures")
    for k, count in COUNTS.items():
        require(sum(name.startswith("std."+k+".") for name in public) == count, k)
    for name, sig in public.items():
        spec = sig["interface"]
        key, member = name.rsplit(".", 1)
        require(spec["module"] == key.replace(".", "$")+"$$"+member
                and spec["source"] == modules[name], f"{name}: wrong interface source")
        require(spec["format"] == "xumi-signature-v1" and spec["inputs"] and spec["outputs"],
                f"{name}: incomplete signature")
        lines = source(spec["source"]).read_text(encoding="utf-8").split("\n")
        for port, pin in (spec["inputs"] | spec["outputs"]).items():
            pos = pin["at"]
            token = lines[pos["line"]-1][pos["column"]-1:pos["end_column"]-1]
            require(port == token and pin["width"] > 0, f"{name}: bad pin {port}")
        require(signature_hash(spec) == sig["sha256"], f"{name}: changed signature")
    require(set(report["callers"]) == set(CALLERS), "missing caller")
    for root, keys in CALLERS.items():
        row = report["callers"][root]
        require(row["source"] == digest(v1_source(root+".xdl")), f"{root}: changed caller")
        wanted = {"std."+key for key in keys}
        require(row["keys"] == sorted(wanted), f"{root}: wrong keys")
        require({m.rsplit(".", 1)[0] for m in row["modules"]} == wanted
                and set(row["modules"]) <= modules.keys(), f"{root}: wrong instances")
        if root.startswith("examples/std/"):
            field, path = trace(root)
            rows = path.read_bytes().splitlines()
            require(row["input"] == digest(path) and all("expect" in json.loads(r) for r in rows),
                    f"{root}: changed inputs")
            require(row["summary"] == {"status": "ok", "engine": "interpreter",
                                       field: len(rows), "checked": len(rows)}, f"{root}: incomplete replay")


def signature_hash(value):
    from hashlib import sha256
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
