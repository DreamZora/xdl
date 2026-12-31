"""Bounded Rust V1 protocol; count from saving the source, including cold launch."""
from contextlib import contextmanager
from pathlib import Path
import subprocess
from time import perf_counter_ns

from ..stage7d.check_session import request
from ..stage10.constraints import emit
from . import ASIC, EVENTS, PROJECT, SOURCE, VECTORS, CASES


@contextmanager
def server(root, compiler, expect_failure=False):
    with subprocess.Popen([compiler, "--session-v1"], cwd=root, env={}, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as child:
        try:
            yield child
        finally:
            child.stdin.close()
            if child.wait(timeout=10) != int(expect_failure):
                raise ValueError("failed V1 process")


def save(work, edit, broken=False):
    model = SOURCE.replace("left +& right", "left +& wrong") if broken else edit.source()
    (work/"PipeAdd.xum").write_text(model)
    (work/"period.xumt").write_text((PROJECT.parent/f"p{edit.period}.xumt").read_text())
    (work/"ports.xumt").write_text((PROJECT.parent/"ports.xumt").read_text())
    (work/"events.jsonl").write_text(VECTORS[edit.flip])


def frontend(child, edit, broken=False):
    reply = request(child, dict(version=1, top="PipeAdd.xum", params=dict(W=4),
                                timing=["period.xumt", "ports.xumt"], events="events.jsonl",
                                emit=["v", "timing", "netmap"]))
    if broken:
        fault = reply["diagnostic"]
        if (reply["ok"] or "artifacts" in reply or fault["code"] != "E_NAME"
                or fault["primary"] != dict(file="PipeAdd.xum", line=13, column=30, end_column=35)):
            raise ValueError(f"unexpected error: {fault}")
        return fault, {}
    if not reply["ok"]:
        raise ValueError(reply.get("diagnostic"))
    rows = EVENTS[edit.flip]
    trace = reply["trace"]
    if trace[-1] != dict(checked=len(rows), events=len(rows), engine="interpreter", status="ok"):
        raise ValueError("partial simulation")
    for index, (event, row) in enumerate(zip(trace[:-1], rows, strict=True), 1):
        if event != dict(event=index, after=row["expect"]):
            raise ValueError(f"{edit.name} event {index}: {event} expected {row}")
    data = reply["artifacts"]
    timing = data["timing"]
    clock, = timing["clocks"]
    if (timing != data["netmap"]["timing"] or int(clock["period_ns"]) != edit.period
            or int(clock["frequency_hz"]) * edit.period != 10**9 or clock["port"] != "clk"):
        raise ValueError("stale constraint or netmap")
    data["sdc"] = emit(timing, "sdc", ASIC.toolchain.config["source_edges"])
    return data, {k: reply[k] for k in ("rebuilt", "reused", "timing_rebound", "plan_reused")}


def diagnostics(root, compiler, count):
    """Alternate warm and clean order. Never measure recovery in a poisoned cache."""
    from contextlib import nullcontext
    from tempfile import TemporaryDirectory

    edit = CASES[0]
    timings = []
    with server(root, compiler, True) as child:
        save(root, edit)
        baseline, _ = frontend(child, edit)
        for i in range(count):
            results, row = {}, {}
            for warm in ((False, True) if i % 2 else (True, False)):
                key = "warm" if warm else "clean"
                row[key] = {}
                for fault, label in ((True, "error"), (False, "repair")):
                    with TemporaryDirectory(dir=root) as tmp:
                        work = root if warm else Path(tmp)
                        start = perf_counter_ns()
                        save(work, edit, broken=fault)
                        with (nullcontext(child) if warm else server(work, compiler, fault)) as proc:
                            result, _ = frontend(proc, edit, broken=fault)
                            row[key][label] = perf_counter_ns()-start
                    if not fault and result != baseline:
                        raise ValueError("repair changed checked result")
                    if fault:
                        results[key] = result
            if results["warm"] != results["clean"]:
                raise ValueError("different source diagnostics")
            timings.append(row)
    return dict(diagnostic=results["warm"], ns=timings)
