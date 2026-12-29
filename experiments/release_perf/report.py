"""Reconstruct both workloads, report direction separately from functional success."""
import argparse
from datetime import datetime
from pathlib import Path
from statistics import median

from ..stage72 import encode, require
from ..stage74 import digest
from ..stage83legacy import read
from ..stage86edits import RC2, SYSTEMS, Design
from ..stage86reuse import CPUS, EDITS
from ..stage86reuse.report import audit as audit_edits
from ..stage87mixed import LENGTHS
from ..stage87mixed.report import LONG, audit as audit_mixed
from . import BASE, HERE, PINNED, verify_engines
from .delivery import verify as verify_delivery


def edits(windows, info):
    baseline = read(HERE.parent / "stage86phases/first/samples.json.gz")
    require(baseline["compilers"]["rc2"] == RC2, "original edit oracle")
    programs = dict(A=BASE, R=BASE, B=info["programs"]["fast"])
    output = {}
    previous = 0
    for cpu, window in zip(CPUS, windows, strict=True):
        host = window["host"]
        start, end = (datetime.fromisoformat(host[k]).timestamp() for k in ("start", "end"))
        require(previous < start < end and host["cpu"] == cpu
                and host["kernel"] and host["model"] and host["python"], "edit window")
        require((previous > 0 or 0 <= host["load_start"][0] < 12)
                and all(len(host[k]) == 3 and min(host[k]) >= 0 for k in ("load_start", "load_end")),
                "load at edit window")
        previous = end
        require(window["build"] == info and window["programs"] == programs
                and window["systems"].keys() == SYSTEMS.keys(), "edit inputs")
        for name, rows in window["systems"].items():
            result = audit_edits(rows, baseline["systems"][name], Design(name), cpu)
            steps = result["steps"]
            selected = {s: round(100*(steps[s]["wall"]["ratio"] - 1), 4) for s in (*EDITS, "error", "repair")}
            flagged = [(k, m, step[m]["status"]) for k, step in steps.items() for m in ("wall", "cpu")
                       if step[m]["status"] in ("uncertain", "slower", "no_resolution")]
            output[f"{cpu}.{name}"] = dict(requests=len(rows["rows"]), change_pct=selected,
                                          flags=flagged, p95=result["tail"], peak=result["peak_risk"])
    return output, previous


def throughput(data, cpu, name, key):
    walls = [row["timings"][key]["wall"] for row in data["samples"]
             if str(row["cpu"]) == cpu and row["case"] == name and row["label"] == "fast"]
    rates = [LENGTHS[name] * 1e9 / wall for wall in walls]
    return dict(minimum_rows_s=min(rates), median_rows_s=median(rates))


def replay(data, ids, after):
    report = audit_mixed(data, expected_tools=ids)
    require(data["loads"]["10.1"][0] < 12 and data["intervals"]["10"]["start_ns"] > after*1e9,
            "replay order or load")
    details, slower = {}, []
    for cpu, cases in report["windows"].items():
        for name, steps in cases.items():
            for key in LONG:
                result = details[f"{cpu}.{name}.{key}"] = throughput(data, cpu, name, key)
                for metric in ("wall", "cpu"):
                    item = result[metric] = steps[key][metric]
                    if item["delta_pct"] > item["noise_pct"] and item["alt_pct"] > 0:
                        slower.append([cpu, name, key, metric])
    risks = report["decision"]["risks"]
    repeated = sorted(set(tuple(row[1:]) for row in risks + slower if row[0] == "10")
                      & set(tuple(row[1:]) for row in risks + slower if row[0] == "12"))
    return dict(requests=report["timed_requests"], observations=report["matched_observations"],
                long_requests=details, environment=report["environment"], p95_or_peak=risks,
                slower=slower, repeated=repeated, not_faster=report["decision"]["long_not_confirmed"])


def review(root):
    manifest = read(root / "manifest.json")
    ids = manifest["programs"]
    release = read(HERE.parent / "release/build.json")
    require(ids == PINNED and release["programs"]["static"] == release["package"]["compiler"] == ids["fast"]
            and release["programs"]["orc"] == ids["llvm"] and release["package"]["channel"] == "stable"
            and release["package"]["version"] == "1.0.0", "programs")
    expected = ("control.json.gz", "edits.json.gz", "mixed.json.gz", "delivery.json.gz")
    require({k: digest(root / k) for k in expected} == manifest["files"], "sample identity")
    control = read(root / expected[0])
    require(control["programs"] == ids, "control programs")
    count = verify_engines(control["engines"])
    info = dict(control=manifest["files"][expected[0]], programs=ids)
    edit, end = edits(read(root / expected[1]), info)
    return dict(programs=ids, engine_replies=count, delivery=verify_delivery(read(root / expected[3]), ids["fast"]),
                edits=edit, mixed=replay(read(root / expected[2]), ids, end))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("work", type=Path, nargs="?", default=HERE / "results")
    print(encode(review(cli.parse_args().work)).decode(), end="")
