import argparse
from collections import defaultdict
import gzip
from itertools import permutations
import json
import os
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from time import perf_counter_ns, sleep, time_ns

from ..stage72 import require
from ..stage74 import digest, encoded
from ..stage83legacy import read
from ..stage87counter.__main__ import child, exchange
from ..stage87decode import ROOT, SOURCES, sha
from ..stage87follow import HERE as FOLLOW
from ..stage87follow.report import tools
from ..stage87mixed.__main__ import LABELS
from ..stage87mixed.report import guard
from . import CPUS, HERE, MODES, ROUNDS


def expected():
    original = read(FOLLOW / "samples.json.gz")
    request = encoded(dict(version=1, top="Pipeline.xdl"))
    response = encoded(dict(version=1, artifacts={}, ok=True, top="Pipeline", plan_reused=False,
                            rebuilt=["Pipeline"], reused=[], timing_rebound=True))
    source, signature = SOURCES["Pipeline"]
    text = (ROOT / source).read_bytes()
    require(sha(text) == signature, "source changed")
    for name in ("pipe", "event", "held"):
        require(original["inputs"][name]["files"]["Pipeline.xdl"] == signature and
                original["timed"][name]["source"] == [sha(request), sha(response)], "different first request")
    return request, response, text


def schedule(cpu):
    orders = tuple(permutations(LABELS))
    for i in range(ROUNDS):
        for mode in MODES if (i + CPUS.index(cpu)) % 2 == 0 else MODES[::-1]:
            order = orders[(i + MODES.index(mode)) % 6]
            for label in order if cpu == CPUS[0] else reversed(order):
                yield i+1, mode, label


def ready(proc):
    # Only inspect our own child. Do not retain syscall arguments or addresses.
    deadline = perf_counter_ns() + 2_000_000_000
    path = Path(f"/proc/{proc.pid}/syscall")
    while perf_counter_ns() < deadline:
        if path.read_text().split()[:2] == ["0", "0x0"]:
            return
        require(proc.poll() is None, "child stopped before stdin")
        sleep(0.00005)
    raise RuntimeError("did not observe read(0) before first input")


def sample(folder, exe, mode, req, reply):
    start = perf_counter_ns()
    with child(folder, exe, 0) as proc:
        spawned = perf_counter_ns()
        if mode == "ready":
            ready(proc)
        before = perf_counter_ns()
        raw, metrics = exchange(proc, req, False)
        total = perf_counter_ns() - start
        require(raw == reply, "different cold reply")
        return dict(response=sha(raw), total=total, launch=spawned-start, barrier=before-spawned, **metrics)


def identity():
    req, reply, text = expected()
    ids = tools()
    return dict(programs={k: ids[k] for k in LABELS}, inputs=list(map(sha, [req, reply, text])),
                reference=digest(FOLLOW / "samples.json.gz"))


def collect(exes):
    require(platform.machine() == "x86_64" and platform.system() == "Linux", "Linux x86-64 required")
    request, reply, text = expected()
    receipt = identity()

    def check():
        require({k: digest(v) for k, v in exes.items()} == receipt["programs"], "different program")

    check()
    require(not exes["base"].samefile(exes["repeat"]), "use two builds")
    windows = []
    mask = os.sched_getaffinity(0)
    try:
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            path = folder / "Pipeline.xdl"
            path.write_bytes(text)
            for cpu in CPUS:
                require(cpu in mask and os.getloadavg()[0] < 12, "load or affinity")
                os.sched_setaffinity(0, {cpu})
                window = dict(cpu=cpu, start=time_ns(), load=os.getloadavg()[0], records=[])
                for i, mode, label in schedule(cpu):
                    row = sample(folder, exes[label], mode, request, reply)
                    window["records"].append(dict(round=i, mode=mode, label=label, **row))
                window.update(end=time_ns(), load_end=os.getloadavg()[0])
                require(os.sched_getaffinity(0) == {cpu} and path.read_bytes() == text, "window changed")
                windows.append(window)
    finally:
        os.sched_setaffinity(0, mask)
    check()
    return dict(identity=receipt, windows=windows)


def verify(data):
    require(data["identity"] == identity(), "wrong trial")
    results = {}
    end = 0
    for cpu, window in zip(CPUS, data["windows"], strict=True):
        require(cpu == window["cpu"] and 0 <= window["load"] < 12 and 0 <= window["load_end"] and
                end < window["start"] < window["end"], "window mismatch")
        end = window["end"]
        groups = defaultdict(list)
        for row, key in zip(window["records"], schedule(cpu), strict=True):
            require((row["round"], row["mode"], row["label"]) == key and
                    row["response"] == data["identity"]["inputs"][1], "wrong request or reply")
            require(all(type(row[f]) is int and row[f] >= 0 for f in
                        ("first", "wall", "tail", "cpu", "wait", "total", "launch", "barrier")) and
                    row["wall"] == row["first"] + row["tail"] > 0 and row["launch"] > 0 and
                    row["total"] >= row["launch"] + row["barrier"] + row["wall"], "invalid clock")
            groups[(key[1], key[2])].append(row)
        for mode in MODES:
            fields = results[f"{cpu}.{mode}"] = {}
            for f in ("wall", "first", "cpu", "total", "launch", "barrier", "wait"):
                attr = {k: sorted(x[f] for x in groups[mode, k]) for k in LABELS}
                p95 = {k: a[(95*ROUNDS+99)//100-1] for k, a in attr.items()}
                fields[f] = dict(p95=p95, **(guard(p95) if f in ("wall", "total") else {}))
    return results


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in (*LABELS, "out"):
        cli.add_argument("--"+arg, type=Path)
    args = cli.parse_args()
    if all(vars(args).values()):
        result = collect({k: getattr(args, k).resolve() for k in LABELS})
        with args.out.open("xb") as stream:
            stream.write(gzip.compress(encoded(result), mtime=0))
        path = args.out
    elif not any(vars(args).values()):
        path = HERE / "samples.json.gz"
    else:
        cli.error("supply --base --repeat --fast --out together")
    print(json.dumps(verify(read(path)), indent=2))
