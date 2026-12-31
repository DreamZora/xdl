"""Interleave five project runs; time only V1 requests and complete replies."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.stage78lang.replay import require
from experiments.stage92.integration.measure import session
from experiments.stage93.boundary.__main__ import edits
from . import POINTS, TOP, VARIANTS, caller, changes, stage
from .oracle import vectors

ORDER = (*VARIANTS, "control")
STEPS = ("open", "repeat", "joint", "undo_both", "timer", "undo_timer")


def prepare(work, kind):
    work.mkdir()
    roots = stage(work, kind)
    requests = []
    point = POINTS[0]
    for name in STEPS:
        policy = name if name in ("joint", "timer") else None
        rows = vectors(*point, policy is not None, policy == "joint")
        rel = name + ".jsonl"
        (work / rel).write_text("".join(json.dumps(row) + "\n" for row in rows))
        req = dict(version=1, top=TOP, library_roots=roots, params=caller(kind, point, policy),
                   sim=rel, emit=[])
        trace = [dict(sample=i, before=r.get("before"), after=r["expect"])
                 for i, r in enumerate(rows, 1)]
        trace.append(dict(status="ok", engine="interpreter", samples=len(rows), checked=len(rows)))
        patch = changes(kind, policy == "joint") if policy else []
        requests.append((name, patch, (json.dumps(req) + "\n").encode(), trace))
    return requests


def measure(compiler):
    with TemporaryDirectory() as tmp:
        paths = {label: Path(tmp)/label for label in ORDER}
        jobs = {label: prepare(path, "explicit" if label == "control" else label)
                for label, path in paths.items()}
        stats = {label: {step: [] for step in (*STEPS, "peak_kib")} for label in ORDER}
        for turn in range(105):
            start = turn % len(ORDER)
            for label in ORDER[start:] + ORDER[:start]:
                origin = perf_counter_ns()
                with session(paths[label], compiler, faults=False) as proc:
                    for step, patch, packet, trace in jobs[label]:
                        with edits(paths[label], patch):
                            then = origin if step == "open" else perf_counter_ns()
                            proc.stdin.write(packet)
                            proc.stdin.flush()
                            raw = proc.stdout.readline()
                            stats[label][step].append(perf_counter_ns()-then)
                            out = json.loads(raw)
                            require(out["ok"] and out["trace"] == trace, (label, step))
                            require(out["plan_reused"] == (step == "repeat"), out["rebuilt"])
                    hwm = Path(f"/proc/{proc.pid}/status").read_text().split("VmHWM:")[1].split()[0]
                    stats[label]["peak_kib"].append(int(hwm))
        return stats


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    data = dict(affinity=sorted(os.sched_getaffinity(0)), load=os.getloadavg()[0])
    data["stats"] = measure(parser.parse_args().compiler.resolve(strict=True))
    print(json.dumps(data))
