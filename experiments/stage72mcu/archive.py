"""Retain the actual seven reports and check the archived observations offline."""
import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path

from xdl_tools.coverage import require
from ..stage6a.oracle import _unique_object
from . import INPUTS, PINS, check, historical, read, width_change


def fingerprint(text):
    return sha256(text.encode()).hexdigest()


def check_cost(cost):
    counts = cost["counts"]
    require((counts["children"], counts["definitions"], counts["register_bits"], counts["memory_bits"],
             counts["clock_bindings"], counts["sta"]) == (18, 16, 3105, 16384, 13, "not_run"), "changed setup")
    replay = cost["simulation"]
    require(replay["samples"] == 4870 and replay["samples_per_second"] ==
            round(4870*10**9/replay["ns"], 3), "incorrect rate")
    a, b, c = cost["edits"]
    require(a["sv"] == c["sv"] == cost["cold"]["sv"]["sha256"] and a["sv"] != b["sv"]
            and b["sv"] == cost["buffers_cold"]["sha256"]
            and all(row["rebuilt"] == ["DmaSoc"] and row["reused"] == 15 for row in (b, c)),
            "wrong cache policy recovery")
    for row in [*cost["cold"].values(), cost["buffers_cold"], replay]:
        require(row["peak_kib"] > 0 and row["ns"] > 0 and row["bytes"] > 0, "missing cost")
    for row in cost["edits"]:
        require(row["peak"] >= row["rss"] > 0 and row["ns"] > 0, "missing edit cost")


def verify(report, raw, sha):
    require(report["compiler_sha256"] == sha and report["static_verified"] is True
            and report["quick"] is False, "expected full static candidate")
    require(set(report["runs"]) == set(raw["cases"]) == set(INPUTS)
            and report["reference_sha256"] == PINS, "missing case or changed reference inputs")
    check_cost(report["cost"])
    irq = historical("irq")["projects"]
    fixed = {name: width_change(raw["sv"][name].encode(), ref["rtl"]["sv"]) for name, ref in irq.items()}
    require(fixed == report["sv"], "changed SV")
    for name, case in raw["cases"].items():
        run = report["runs"][name]
        require(run["status"] == "passed" and run["ns"] > 0 and run["peak_kib"] > 0
                and run["reference"] == INPUTS[name][1], f"{name}: incomplete run")
        for blob in ("report", "log"):
            require(fingerprint(case[blob]) == run[blob+"_sha256"], f"{name}: changed {blob}")
        rec = json.loads(case["report"], object_pairs_hook=_unique_object)
        require(check(name, rec, sha, report["version"], fixed) == run["checked_sha256"],
                f"{name}: changed checks")


def save(root, out, sha):
    report = read(root/"results.json")
    cases = {name: dict(report=(root/(name+".json")).read_text(),
                        log=(root/(name+".log")).read_text()) for name in INPUTS}
    raw = dict(cases=cases, sv={name: (root/("sv-"+name)/"Mcu.sv").read_text() for name in report["sv"]})
    verify(report, raw, sha)
    out.mkdir(parents=True)
    (out/"results.json").write_bytes((root/"results.json").read_bytes())
    (out/"raw.json.gz").write_bytes(gzip.compress(json.dumps(raw, sort_keys=True).encode(), mtime=0))


def audit(root, sha):
    raw = json.loads(gzip.decompress((root/"raw.json.gz").read_bytes()), object_pairs_hook=_unique_object)
    verify(read(root/"results.json"), raw, sha)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sha256", required=True, help="expected candidate executable digest")
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--from-run", type=Path, help="create the archive from a fresh run")
    args = parser.parse_args()
    if args.from_run:
        save(args.from_run, args.archive, args.sha256)
    audit(args.archive, args.sha256)
    print("MCU offline evidence checked", args.archive)
