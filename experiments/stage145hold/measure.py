"""Time identical, verified one-shot and resident edits of the two calibration sources."""
import argparse
from contextlib import ExitStack
import csv
import json
import os
from pathlib import Path
from shutil import copy
import signal
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.stage74edits import FORMAL, wire
from experiments.stage74edits.measure import finish, launch, memory, timeout
from experiments.stage78lang import require
from experiments.stage86edits.measure import exchange
from experiments.stage92.mask.clients import edit
from experiments.stage107.__main__ import expected, write_rows
from .oracle import meters
from .specialize import concrete

HERE = Path(__file__).resolve().parent
ARMS = ("explicit", "generic")
MODES = ("fresh", "resident")


def fixtures(work, arm):
    normal = concrete() if arm == "concrete" else (HERE / arm / "calibrate.xum").read_text()
    wide = edit(normal, "W: pos = 5,", "W: pos = 65,")
    wrong = edit(wide, "out pressure: sint[S]", "out pressure: uint[S]")
    for step, source, width in [("initial", normal, 5), ("widen", wide, 65),
                                ("error", wrong, 65), ("repair", wide, 65),
                                ("undo", normal, 5)]:
        rows = meters(w=width)[2][:5]
        filename = f"w{width}.jsonl"
        write_rows(work, rows, filename)
        payload = wire(dict(version=1, top="calibrate.xum", sim=filename, emit=[]))
        yield step, (source, payload, expected(rows))


def verify(proc, job, fault):
    source, payload, trace = job
    result = json.loads(exchange(proc, payload))
    if fault:
        diag = result["diagnostic"]
        at = diag["primary"]
        token = source.splitlines()[at["line"] - 1][at["column"] - 1:at["end_column"] - 1]
        require(not result["ok"] and diag["code"] == "E_TYPE" and token, diag)
    else:
        require(result["ok"] and result["trace"] == trace, result.get("diagnostic"))
    return int(bool(result.get("plan_reused")))


def sample(exe, root, out, arms):
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(("round", "mode", "arm", "step", "checked_ns", "peak_kib", "reused"))
    jobs, servers = {}, {}
    for arm in arms:
        work = root / arm
        work.mkdir()
        copy(exe, work / "xumi")
        jobs[arm] = dict(fixtures(work, arm))
    with ExitStack() as stack:
        for i in range(FORMAL + 1):
            ops = ("widen", "error", "repair", "undo") if i else ("initial",)
            for j, step in enumerate(ops):
                for mode in (MODES if (i+j) % 2 else MODES[::-1]):
                    for arm in (arms if (i+j) % 2 else arms[::-1]):
                        work = root / arm
                        job = jobs[arm][step]
                        start = perf_counter_ns()
                        (work / "calibrate.xum").write_text(job[0])
                        if mode == "fresh":
                            with launch(work / "xumi", work) as proc:
                                reuse = verify(proc, job, step == "error")
                                elapsed = perf_counter_ns() - start
                                peak = memory(proc)[1]
                                finish(proc, step == "error")
                        else:
                            if not i:
                                servers[arm] = stack.enter_context(launch(work / "xumi", work))
                            proc = servers[arm]
                            reuse = verify(proc, job, step == "error")
                            elapsed = perf_counter_ns() - start
                            peak = memory(proc)[1]
                        writer.writerow((i, mode, arm, step, elapsed, peak, reuse))
        for proc in servers.values():
            finish(proc, True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--concrete", action="store_true", help="keep mappings; use concrete types")
    args = parser.parse_args()
    require(len(os.sched_getaffinity(0)) == 1, "pin to one CPU using taskset")
    signal.signal(signal.SIGALRM, timeout)
    compare = ("concrete", "generic") if args.concrete else ARMS
    with TemporaryDirectory() as folder:
        sample(args.compiler.resolve(strict=True), Path(folder), sys.stdout, compare)
