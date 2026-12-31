"""N4b release gates. Runtime costs and candidate identities are not baselines."""
from collections import Counter
import json
from pathlib import Path

from xumi_tools.coverage import require
from ..n4b import firmware, generate
from ..stage7a.runner import check_hierarchy
from ..stage7d.measure import digest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def load(path):
    return json.loads(path.read_bytes())


def pins():
    from ..holdout import recorded
    from hashlib import sha256
    files = load(HERE/"inputs.json")
    for name, sha in files.items():
        require(sha256(recorded(HERE.parent/name)).hexdigest() == sha, f"reference changed: {name}")
    return files


def compare(actual, expected, where):
    """Name the first differing field, treating booleans and numbers separately."""
    require(type(actual) is type(expected), f"{where}: wrong type")
    if isinstance(expected, dict):
        require(actual.keys() == expected.keys(), f"{where}: unexpected or missing fields")
        for name in expected:
            compare(actual[name], expected[name], f"{where}.{name}")
    elif isinstance(expected, list):
        require(len(actual) == len(expected), f"{where}: wrong length")
        for n, pair in enumerate(zip(actual, expected, strict=True)):
            compare(*pair, f"{where}[{n}]")
    else:
        require(actual == expected, f"{where}: expected {expected}, got {actual}")


def check_board(actual, binary, quick=False):
    ref = load(HERE.parent/"n4b/results.json")
    require(actual["tools"]["xdl_sha256"] == binary, "wrong board compiler")
    profiles = ("poll",) if quick else firmware.PROFILES
    require(set(actual["projects"]) == set(profiles), "missing or extra board profile")
    require(actual["rebuilt"] is not quick, "wrong firmware source")
    for key in ("top", "engine", "outputs", "bits"):
        compare(actual[key], ref[key], key)
    summary = {}
    for profile in profiles:
        sample = actual["projects"][profile]
        # Historical ORC ran separately and rejected native memories.
        expected = dict(ref["projects"][profile], orc="not_run")
        if quick:
            expected["observation_faults"] = {}
        compare(sample, expected, profile)
        mem, cpu = sample["memory"], sample["cpu"]
        jobs = mem["commands"]
        require(all(j["last_store"] < j["last_write"] < j["response"] < j["ack"] for j in jobs)
                and all(a["ack"] < b["start"] for a, b in zip(jobs, jobs[1:])), "completion order")
        summary[profile] = dict(samples=sample["samples"], scan=sample["scan"], phases=sample["phases"],
                                irq=cpu["irq_at"], mret=cpu["mret_at"], retired=cpu["retired"],
                                cpu_wins=mem["cpu"]["wins"], dma_wins=mem["dma"]["wins"],
                                guards=mem["guards"], memory_sha256=mem["memory_sha256"],
                                vector_sha256=sample["vectors_sha256"], firmware=sample["firmware_sha256"],
                                project=sample["manifest_sha256"], attempts=jobs,
                                observation_faults=len(sample["observation_faults"]),
                                source_faults=len(sample.get("source_faults", {})))
    return summary


def check_extra(cache, recovery, binary):
    require(cache["compiler"] == recovery["compiler_sha256"] == binary, "wrong additional compiler")
    compare(cache["cases"], load(HERE.parent/"n4b/cache/results.json")["cases"], "cache")
    expected = dict(load(HERE.parent/"n4b/recovery.json"), compiler_sha256=binary)
    compare(recovery, expected, "recovery")
    return dict(cache={k: {name: c[name] for name in ("samples", "scan", "exit", "contested",
                                                      "first_stale", "project_sha256", "rom_sha256")}
                       for k, c in cache["cases"].items()}, recovery=recovery)


def inventory(ir):
    units = ir["definitions"]
    require(ir["top"] == generate.TOP, "wrong IR top")
    check_hierarchy(units, generate.graph())
    counts = Counter(definitions=len(units))

    def visit(name):
        u = units[name]
        counts.update(instances=1, register_bits=sum(s["width"] for s in u["signals"].values()
                                                     if s["role"] == "register"))
        for m in u.get("memories", {}).values():
            counts["memories"] += 1
            counts[m["kind"]+"_bits"] += m["depth"]*m["width"]
        for child in u.get("instances", {}).values():
            visit(child["definition"])

    visit(generate.TOP)
    compare(dict(counts), dict(definitions=32, instances=65, register_bits=5079,
                               memories=13, ram_bits=42904, rom_bits=8192), "IR")
    return dict(counts)
