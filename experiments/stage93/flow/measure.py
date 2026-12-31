"""Latency to a checked conveyor response, including the save and V1 transfer."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import select
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.stage78lang.replay import require
from experiments.stage92.integration.measure import session
from .__main__ import HERE, LIBRARY, REPORT, ROOT
from .edit.check import rows

VERSIONS = ("manual", "control", "usinglib")
PHASES = ("fresh", "repeat", "error", "repair")
PAIRS = 101


def checked(proc, label, packet, phase, expected, start):
    proc.stdin.write(packet)
    proc.stdin.flush()
    if not select.select([proc.stdout], [], [], 10)[0]:
        raise TimeoutError("missing V1 reply")
    reply = json.loads(proc.stdout.readline())
    if phase == "error":
        err = reply["diagnostic"]
        line = 30 if label not in ("manual", "control") else 57
        require(err["code"] == "E_NAME" and err["instance"] == "conveyor"
                and err["primary"] == dict(file="unit.xum", line=line, column=15, end_column=23), err)
    else:
        require(reply["trace"] == expected and not reply["artifacts"], label)
        require(reply["plan_reused"] == (phase == "repeat"), label)
        total = 6 if label not in ("manual", "control") else 1
        count = dict(fresh=total, repeat=0, repair=1)[phase]
        require(len(reply["rebuilt"]) == count and len(reply["reused"]) == total - count, reply.keys())
        if phase == "repair":
            require(reply["rebuilt"] == ["conveyor"], label)
    return perf_counter_ns() - start


def measure(work, exe, library, direct=False):
    labels = ("files", "duplicate", "usinglib") if direct else VERSIONS
    sample = rows()[0][:96]
    expected = [dict(sample=i, before=row.get("before"), after=row["expect"])
                for i, row in enumerate(sample, 1)]
    expected.append(dict(samples=len(sample), checked=len(sample), engine="interpreter", status="ok"))
    apps = {label: work / label for label in labels}
    sources, packets = {}, {}
    for key, path in apps.items():
        path.mkdir()
        version = "manual" if key == "control" else key
        req = dict(version=1, top="unit.xum", library_roots=[str(library)], emit=[], sim="short.jsonl")
        if direct:
            version = "usinglib"
        sources[key] = (HERE / "edit" / version / "final.xum").read_text()
        if direct and key != "usinglib":
            # Hold the topology fixed; provide the same six files directly rather than via indexes.
            source = sources[key].replace("import std.flow\nimport std.queues", "\n")
            sources[key] = source.replace("flow.", "").replace("queues.", "")
            req["libs"] = [str(library / "std" / (name + ".xum")) for name in
                           ("skid", "cut_ready", "fifo", "fifo_pair", "fifo_ring", "sync_fifo")]
            del req["library_roots"]
        packets[key] = (json.dumps(req) + "\n").encode()
        (path / "unit.xum").write_text(sources[key])
        (path / "short.jsonl").write_text("".join(json.dumps(row) + "\n" for row in sample))
    result = dict(edges=len(sample), samples_ns={k: {phase: [] for phase in PHASES} for k in labels},
                  peak_kib={}, affinity=sorted(os.sched_getaffinity(0)), load_1m=[os.getloadavg()[0]])
    with ExitStack() as stack:
        hot = {key: stack.enter_context(session(path, exe, faults=True)) for key, path in apps.items()}
        for key in labels:
            checked(hot[key], key, packets[key], "fresh", expected, perf_counter_ns())
        for i in range(PAIRS):
            for offset, phase in enumerate(PHASES):
                order = (i + offset) % len(labels)
                for key in labels[order:] + labels[:order]:
                    path = apps[key] / "unit.xum"
                    text = sources[key]
                    start = perf_counter_ns()
                    if phase == "fresh":
                        with session(apps[key], exe, faults=False) as proc:
                            elapsed = checked(proc, key, packets[key], phase, expected, start)
                    else:
                        if phase == "error":
                            path.write_text(text.replace("drive hops", "drive hops_bad"))
                        if phase == "repair":
                            path.write_text(text + f"// repair {i:03d}\n")
                        elapsed = checked(hot[key], key, packets[key], phase, expected, start)
                    result["samples_ns"][key][phase].append(elapsed)
        for key, proc in hot.items():
            status = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
            result["peak_kib"][key] = int(next(s for s in status if s.startswith("VmHWM:")).split()[1])
    result["load_1m"].append(os.getloadavg()[0])
    return result


def summary(report):
    for label in report["samples_ns"]:
        values = []
        for phase in PHASES:
            data = report["samples_ns"][label][phase]
            require(len(data) == PAIRS and min(data) > 0, (label, phase))
            values.append([round(v / 1e6, 3) for v in (median(data), sorted(data)[95])])
        print(label, "P50/P95 ms", dict(zip(PHASES, values)), "peak KiB", report["peak_kib"][label])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--library-root", type=Path, default=LIBRARY)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--files", action="store_true", help="compare direct --lib and logical imports")
    args = parser.parse_args()
    if args.out:
        with TemporaryDirectory() as tmp:
            report = measure(Path(tmp), args.compiler.resolve(), args.library_root.resolve(), args.files)
        args.out.write_text(json.dumps(report, sort_keys=True) + "\n")
    else:
        for stem in ("files", "files_repeat") if args.files else ("feedback", "repeat"):
            print(stem)
            summary(json.loads(REPORT.with_name(stem + ".json").read_text()))
        return
    summary(report)


if __name__ == "__main__":
    main()
