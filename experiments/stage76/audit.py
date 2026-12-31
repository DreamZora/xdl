"""Offline replay of the acceptance checks over an existing migration record."""
import argparse
import json
from pathlib import Path

from xumi_tools.coverage import require
from xumi_tools.project import digest
from . import PHASES, fingerprint, inventory
from .__main__ import compare

FAILURES = dict(missing="launch_error", permission="launch_error", timeout="timeout", signal="signal",
                exit="exit_error", empty="missing_output", diagnostic="diagnostic")


def read(path):
    return json.loads(path.read_bytes())


def check_processes(phase, record):
    root = phase / "process"
    source = digest(phase / "工程 A/stdlib/trial/XStored.xdl")
    require(set(record["tools"]) == set(FAILURES), "missing failures")
    for name, status in FAILURES.items():
        observed = record["tools"][name]
        require(observed["status"] == observed["replay"] == status and observed["recovered"] == "ok",
                "wrong reported tool status")
        original = (None, None)
        replayed = (None, None)
        fixed = 0
        attempts = list((root / name).glob("attempt-*"))
        require(len(attempts) == 3, f"expected three attempts for {name}")
        for attempt in attempts:
            req, report = read(attempt / "request.json"), read(attempt / "result.json")
            require(req["inputs"] == {"XStored.xdl": source} and digest(attempt / "inputs/XStored.xdl") == source,
                    "retry input mismatch")
            if report["status"] == "ok":
                require(req["executables"] == {req["argv"][0]: record["compiler"]}
                        and digest(attempt / "work/report.json") == record["tools"][name]["report"],
                        "different retry tool or output")
                fixed += 1
                continue
            require(report["status"] == status, "wrong failure class")
            if name in ("missing", "permission"):
                code = 2 if name == "missing" else 13
                require(f"Errno {code}" in report["launch_error"], "wrong launch error")
            elif name == "signal":
                require(report["signal"] == 11 and report["returncode"] == -11, "wrong signal")
            elif name == "exit":
                require(report["signal"] is None and report["returncode"] == 139, "wrong exit status")
            elif name == "empty":
                require((attempt / "work/report.json").read_bytes() == b"", "expected empty report")
            if req["replay_of"]:
                replayed = (Path(req["replay_of"]).name, req["argv"])
            else:
                original = (attempt.name, req["argv"])
        require(fixed == 1 and original == replayed and original[0], "missing or unrelated replay")


def audit(root):
    raw = inventory(root)
    del raw["sha256.json"]
    require(raw == read(root / "sha256.json"), "missing or changed migration files")
    summary = read(root / "results.json")
    require(digest(root / "saved-xdl") == summary["kits"]["old"]["compiler"], "different backup binary")
    records = {}
    for name in PHASES:
        phase = root / name
        record = records[name] = read(phase / "report.json")
        require(record == summary["observations"] | summary["phases"][name], f"different report: {name}")
        require(fingerprint(inventory(phase / "工程 A")) == record["project"]
                and digest(phase / "工程 A/xdl.lock") == record["lock"]
                and digest(phase / "工程 A/bank.lock") == record["binding"]["lock"]
                and digest(phase / "bundle.json") == record["bundle"], "project or snapshot changed")
        require({k: fingerprint(v) for k, v in read(phase / "catalog.json").items()} == record["catalog"],
                "catalog mismatch")
        check_processes(phase, record)
    require(compare(records, summary["kits"]) == summary["observations"], "inconsistent upgrade")
    return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("record", type=Path)
    p.add_argument("--compare", action="store_true")
    args = p.parse_args()
    result = audit(args.record)
    if args.compare:
        require(result == read(Path(__file__).with_name("results.json")), "different migration archive")
    print("4 phases, 7 failures per phase, 84 recorded tool attempts verified")
