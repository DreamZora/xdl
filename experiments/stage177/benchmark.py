"""Measure native CLI replay and VCD capture separately; no cross-contract speedups."""
from collections import defaultdict
import json
import os
from pathlib import Path
import platform
import re
import resource
from shutil import copy
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from . import (arguments, arguments_for, compare, indexed, prepare, probes,
               publish, reference, require, write_rows)

ROUNDS = 12
VCD = "capture.vcd"
INDEX = VCD + ".json"
WRITES = re.compile(r"^writev?\(\d+<([^>]+)>,.* = (\d+) <([\d.]+)>$")


def commands(root, binary, long):
    """Use the same stimulus bytes in every successful replay, including the two controls."""
    prepare(root)
    periods = (3, 5)
    rows, states = zip(*reference(periods, repeat=64 if long else 1))
    write_rows(root, rows)
    bad = rows[-1]["expect"].copy()
    bad["mark_a"] ^= 1
    write_rows(root, [*rows[:-1], dict(rows[-1], expect=bad)], "fail.jsonl")
    replay = arguments_for(periods) + ["--events", "events.jsonl"]
    capture = ["wave", *replay, "--out", VCD]
    fault = ["wave", *arguments_for(periods), "--events", "fail.jsonl", "--out", VCD]
    selected = probes(["Capture.left.pulse"])
    trigger = ["--on-failure", "--history", "2", *selected]
    jobs = {
        "startup": ["--version"],
        "plain_a": replay,
        "all": capture + probes(states[0]),
        "single": capture + selected,
        "no_failure": capture + trigger,
        "failure": fault + trigger,
        "plain_r": replay,
    }
    jobs = {key: [copy(binary, root / key), *args] for key, args in jobs.items()}
    expected = [dict(event=i, after=row["expect"]) for i, row in enumerate(rows, 1)]
    expected.append(dict(checked=len(rows), engine="interpreter", events=len(rows), status="ok"))
    return jobs, expected, states


def verify(name, data, root, expected, states):
    if name == "startup":
        require(data.startswith(b"xumi "), data)
    elif name.startswith("plain"):
        require([json.loads(line) for line in data.splitlines()] == expected, f"{name} replay")
    else:
        report = json.loads(data)
        if name == "failure":
            event = report["diagnostic"]["event"]
            require(report["status"] == "failed" and event["index"] == len(states)
                    and event["phase"] == "after" and event["signal"] == "mark_a", event)
        else:
            require(report["status"] == "passed", report)
        if name != "no_failure":
            first = len(states) - 2 if name == "failure" else 1
            paths = list(states[0]) if name == "all" else ["Capture.left.pulse"]
            frames = indexed(root / VCD, paths, first, len(states))
            for n in range(max(2, first), len(states) + 1):
                observed = frames[2 * (n - first) + 1]
                compare(observed, {path: states[n - 1][path] for path in paths}, (name, n))


def writing(root, sizes):
    """strace is used only for the separate file-I/O pass, not the wall or RSS sample."""
    samples = {name: dict(calls=0, bytes=0, us=0) for name in sizes}
    for line in (root / "syscalls").read_text().splitlines():
        match = WRITES.match(line.strip())
        if not match:
            continue
        dest, count, seconds = match.groups()
        filename = Path(dest).name
        if filename in samples:
            stat = samples[filename]
            stat["calls"] += 1
            stat["bytes"] += int(count)
            stat["us"] += round(float(seconds) * 1e6)
    for dest, stat in samples.items():
        require(stat["bytes"] == sizes[dest] and stat["calls"] > 0, (dest, stat, sizes))
    return samples


def child_cpu():
    r = resource.getrusage(resource.RUSAGE_CHILDREN)
    return round((r.ru_utime + r.ru_stime) * 1e9)


def collect(root, compiler, long, window, cpu):
    jobs, expected, states = commands(root, compiler, long)
    canonical = {}
    names = list(jobs)
    for i in range(ROUNDS):
        start = i % len(names)
        order = names[start:] + names[:start]
        if (i + window) % 2:
            order.reverse()
        for pos, name in enumerate(order):
            paths = [root / VCD, root / INDEX] if name in ("failure", "single", "all") else []
            modes = ["wall"]
            if i < 3:
                modes.append("peak")
            if i == 0 and paths:
                modes.append("io")
            row = dict(window=window, cpu=cpu, events=len(states), action=name, round=i + 1, pos=pos)
            for mode in modes:
                prefix = []
                if mode == "peak":
                    prefix = ["/usr/bin/time", "-q", "-f", "%M", "-o", "peak"]
                elif mode == "io":
                    prefix = ["strace", "-yy", "-T", "-e", "trace=write,writev", "-o", "syscalls"]
                child = child_cpu()
                begin = perf_counter_ns()
                run = subprocess.run([*prefix, *jobs[name]], cwd=root, capture_output=True, timeout=60)
                elapsed, execution = perf_counter_ns() - begin, child_cpu() - child
                require(run.returncode == int(name == "failure"), (name, run.returncode, run.stderr[:300]))
                if not paths:
                    require(not list(root.glob(VCD + "*")), f"unexpected files in {name}")
                files = {p.name: p.read_bytes() for p in paths}
                if name not in canonical:
                    verify(name, run.stdout, root, expected, states)
                    canonical[name] = run.stdout, files
                require(canonical[name] == (run.stdout, files), (name, i, "nondeterministic output"))
                sizes = {f: len(data) for f, data in files.items()}
                if mode == "wall":
                    row.update(wall_ns=elapsed, cpu_ns=execution, file_bytes=sizes, stdout_bytes=len(run.stdout))
                elif mode == "peak":
                    row["peak_kib"] = int((root / "peak").read_text())
                else:
                    row["writes"] = writing(root, sizes)
                for path in paths:
                    path.unlink()
            yield row


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["window"], row["events"], row["action"]].append(row)
    for (window, count, name), group in groups.items():
        require(len(group) == ROUNDS, (window, count, name))
        times = [r["wall_ns"] / 1e6 for r in group]
        sizes = group[0]["file_bytes"]
        summary = dict(window=window, events=count, action=name, median_ms=median(times),
                       p95_ms=max(times), cpu_ms=median(r["cpu_ns"] for r in group) / 1e6,
                       peak_kib=max(r["peak_kib"] for r in group if "peak_kib" in r),
                       stdout_bytes=group[0]["stdout_bytes"], file_bytes=sizes)
        if sizes:
            summary["writes"] = group[0]["writes"]
        print(json.dumps(summary))
        yield summary


def main():
    args = arguments(__doc__)
    cpus = sorted(os.sched_getaffinity(0))
    rows = []
    for window, cpu in enumerate((cpus[0], cpus[-1])):
        os.sched_setaffinity(0, {cpu})
        for long in (bool(window), not window):
            with TemporaryDirectory() as temp:
                rows.extend(collect(Path(temp).resolve(), args.compiler, long, window, cpu))
    publish(args, dict(host=list(platform.uname()), python=platform.python_version(),
                       rounds=ROUNDS, summary=list(summarize(rows)), rows=rows))


if __name__ == "__main__":
    main()
