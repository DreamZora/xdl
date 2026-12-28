"""Collect the predeclared two-window counter replay, checking every captured byte."""
import argparse
from contextlib import contextmanager
import gzip
import json
import os
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..stage7d.edits import finish
from ..stage72 import encode, require
from ..stage74 import digest, encoded, fixtures, launch
from ..stage83legacy import read
from . import PHASES
from .build import binary
from .report import audit, baseline, schedule


def request(case, path, streaming):
    req = dict(case, version=1, sim=path)
    require(req.pop("events") is False, "not implicit steps")
    if streaming:
        req["stream_trace"] = True
    return encoded(req)


def expected(trace, hit, streaming):
    fields = encoded(dict(artifacts={}, version=1, top="Counter", ok=True, timing_rebound=not hit,
                          plan_reused=hit, rebuilt=[] if hit else ["Counter"],
                          reused=["Counter"] if hit else []))[1:-2]
    rows = b'"trace":[' + trace[:-1].replace(b"\n", b",") + b"]"
    return b"{" + (rows + b"," + fields if streaming else fields + b"," + rows) + b"}\n"


def stats(pid):
    cpu, wait, _ = Path(f"/proc/{pid}/schedstat").read_text().split()
    return int(cpu), int(wait)


def exchange(proc, data, probe):
    cpu, wait = stats(proc.pid)
    start = perf_counter_ns()
    proc.stdin.write(data)
    proc.stdin.flush()
    first = proc.stdout.read(1)
    middle = perf_counter_ns()
    tail = proc.stdout.readline()
    end = perf_counter_ns()
    cpu2, wait2 = stats(proc.pid)
    metrics = dict(wall=end-start, first=middle-start, tail=end-middle, cpu=cpu2-cpu, wait=wait2-wait)
    if probe:
        count, times = json.loads(proc.stderr.readline())
        metrics.update(rows=count, phases=dict(zip(PHASES, times, strict=True)))
    return first + tail, metrics


@contextmanager
def child(path, exe, status):
    process = launch(path, [exe, "--session-v1"])
    try:
        yield process
        finish(process, status)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()


def sample(root, exe, mode, case, one, full):
    live, probe = mode == "stream", mode == "probe"
    with child(root, exe, 0) as proc:
        raw, _ = exchange(proc, request(case, "one.jsonl", live), probe)
        require(raw == expected(one, False, live), "cold request differs")
        raw, metrics = exchange(proc, request(case, "checked.jsonl", live), probe)
        require(raw == expected(full, True, live), "hot request differs")
        lines = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
        metrics["rss_kib"] = int(next(l.split()[1] for l in lines if l.startswith("VmHWM:")))
    return metrics


def fault(root, exe, mode, case, one, full):
    live, probe = mode == "stream", mode == "probe"
    lines = (root / "checked.jsonl").read_bytes().splitlines(keepends=True)
    for i in (12288, 24577):
        row = json.loads(lines[i])
        row["expect"]["value"] ^= 1
        lines[i] = encoded(row)
    (root / "wrong.jsonl").write_bytes(b"".join(lines))
    with child(root, exe, 1) as proc:
        warm, _ = exchange(proc, request(case, "one.jsonl", live), probe)
        require(warm == expected(one, False, live), "warmup")
        raw, _ = exchange(proc, request(case, "wrong.jsonl", live), probe)
        reply = json.loads(raw)
        prefix = full.splitlines()[:12288]
        require(b'"trace":[' + b",".join(prefix) + b"]" in raw, "wrong good prefix")
        diag = reply["diagnostic"]
        event = diag["event"]
        gold = json.loads(full.splitlines()[12288])["after"]["value"]
        require(reply["ok"] is False and diag["code"] == "E_MISMATCH" and
                diag["secondary"]["line"] == 12289 and event["index"] == 12289 and
                event["kind"] == "sample" and event["phase"] == "after" and
                event["signal"] == "value" and event["actual"] == gold and
                event["expected"] == gold ^ 1, "first error")
        recovery, _ = exchange(proc, request(case, "one.jsonl", live), probe)
        require(recovery == expected(one, True, live), "repair")
    return event


def collect(work, base, test, out):
    tools = dict(base=base, test=test)
    probes = {k: binary(work, k) for k in tools}
    info, ids = baseline()
    builds = read(work / "probes.json")

    def verify():
        require({k: digest(v) for k, v in tools.items()} == ids and
                all(digest(v) == builds[k]["compiler"] for k, v in probes.items()), "changed program")

    verify()
    data = dict(input=info, tools=ids, probes=builds, samples=[], controls={}, loads={},
                python=platform.python_version(), kernel=platform.release())
    with TemporaryDirectory() as temp:
        root = Path(temp)
        cases = fixtures(root, base)
        name, case, _, got, full, one = next(cases)
        require(name == "counter" and got == info, "acceptance trace")
        for mode in ("buffer", "stream", "probe"):
            for label, exe in (probes if mode == "probe" else tools).items():
                data["controls"][mode + "." + label] = fault(root, exe, mode, case, one, full)
        for cpu, i, mode, label in schedule():
            if os.sched_getaffinity(0) != {cpu}:
                os.sched_setaffinity(0, {cpu})
            if not data["samples"] or data["samples"][-1]["round"] != i:
                data["loads"][f"{cpu}.{i}"] = os.getloadavg()
            group = probes if mode == "probe" else tools
            exe = group["base" if label == "repeat" else label]
            metrics = sample(root, exe, mode, case, one, full)
            data["samples"].append(dict(core=cpu, round=i, mode=mode, label=label, metrics=metrics))
        require(digest(root / "checked.jsonl") == info["checked"] and
                digest(Path(case["top"])) == info["sources"][0][1], "changed input")
        cases.close()
    verify()
    report = audit(data)
    with out.open("xb") as f:
        f.write(gzip.compress(encode(data), mtime=0))
    print(encode(report).decode(), end="")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ("work", "base", "test"):
        cli.add_argument(arg, type=Path)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    collect(args.work.resolve(), args.base.resolve(), args.test.resolve(), args.out)
