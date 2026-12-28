"""Measure N4b dual-RTL delivery and R8 warm V1 CPU time separately."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import statistics
from tempfile import TemporaryDirectory
from time import clock_gettime_ns

from ..stage74systems import build
from . import digest, encoded, exchange, expect, launch, order, stop
from .process import child
from .report import names, percentiles, require


def warm(work, binary, case, want, one):
    process = launch(work, [binary, "--session-v1"])
    try:
        clock = ctypes.c_int()
        err = ctypes.CDLL(None).clock_getcpuclockid(process.pid, ctypes.byref(clock))
        if err:
            raise OSError(err, os.strerror(err))

        def frame(trace):
            return b"[" + trace[:-1].replace(b"\n", b",") + b"]}\n"

        def request(path):
            return encoded(dict(case, version=1, events=path))

        exchange(process, request("one"), frame(one), False)
        message, trace = request("full"), frame(want)
        start = clock_gettime_ns(clock.value)
        elapsed = exchange(process, message, trace, True)
        cpu = clock_gettime_ns(clock.value) - start
        return {"session": [elapsed, cpu]}
    finally:
        stop(process)


def dual(work, binary, args, files):
    cmd = [binary, *args]
    stats = {}
    for k in ("sv", "v", "map", "verify"):
        if k == "verify":
            flags = ["--verify-map", "map", "--verify-sv", "sv", "--verify-v", "v"]
        else:
            (work / k).unlink(missing_ok=True)
            flags = ["--emit", k, "-o", k]
        measured, out, err = child([*cmd, *flags], work)
        stats[k] = [measured["wall_ns"], measured["user_ns"]+measured["system_ns"]]
        require(not err, f"unexpected diagnostics {err[:250]}")
        if k == "verify":
            reply = json.loads(out)
            require(reply.get("ok") is True and reply["verified"] == ["map", "sv", "v"], "wrong files")
        else:
            checksum = digest(work / k)
            require(not out and files.setdefault(k, checksum) == checksum, "different RTL or map")
    stats["total"] = list(map(sum, zip(*stats.values(), strict=True)))
    return stats


def run(work, raw, tools):
    projects = build(work, tools["base"], before=True)
    c = projects["n4b"]
    args = [c["top"]]
    for lib in c["libs"]:
        args.extend(["--lib", lib])
    for key, image in c["images"].items():
        args.extend(["--image", key+"="+image])
    case = projects["r8"]
    lines = [json.dumps(r, separators=(",", ":")).encode()+b"\n" for r in case.pop("rows")]
    (work / "one").write_bytes(lines[0])
    (work / "full").write_bytes(b"".join(lines))
    raw["vectors"] = digest(work/"full")
    want, one = expect(lines, True), expect(lines[:1], True)
    for name in ("n4b", "r8"):
        data = raw["runs"][name] = []
        for r in range(1, 8):
            for label in order(names().index(name), r):
                exe = tools["test" if label == "test" else "base"]
                stats = (dual(work, exe, args, raw["files"]) if name == "n4b"
                         else warm(work, exe, case, want, one))
                data.append(dict(round=r, label=label, ns=stats))
            print(name, r, flush=True)


def summarize(runs):
    summary = {}
    for name in ("n4b", "r8"):
        sequence = [(r, k) for r in range(1, 8) for k in order(names().index(name), r)]
        require([(s["round"], s["label"]) for s in runs[name]] == sequence, "missing CPU trial")
        stages = ("session",) if name == "r8" else ("sv", "v", "map", "verify", "total")
        for sample in runs[name]:
            stats = sample["ns"]
            require(set(stats) == set(stages) and all(len(v) == 2 and min(v) > 0 for v in stats.values()),
                    "missing CPU timing")
            if name == "n4b":
                for i in range(2):
                    require(sum(stats[k][i] for k in stages[:-1]) == stats["total"][i], "wrong total")
        for key in stages:
            for i, field in enumerate(("wall", "cpu")):
                groups = {k: [s["ns"][key][i] for s in runs[name] if s["label"] == k]
                          for k in ("base", "test", "repeat")}
                result = summary[key+"_"+field] = {k: percentiles(v) for k, v in groups.items()}
                delta = lambda k: [(y/x-1)*100 for x, y in zip(groups["base"], groups[k], strict=True)]
                result["delta_pct"] = round(statistics.median(delta("test")), 3)
                result["noise_pct"] = round(statistics.median(map(abs, delta("repeat"))), 3)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "candidate", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--cpu", type=int, required=True)
    args = parser.parse_args()
    os.sched_setaffinity(0, {args.cpu})
    tools = {"base": args.compiler.resolve(), "test": args.candidate.resolve()}
    raw = dict(cpu=args.cpu, start_load=os.getloadavg(), files={}, runs={},
               tools={k: digest(v) for k, v in tools.items()})
    with TemporaryDirectory() as tmp:
        run(Path(tmp), raw, tools)
    require(raw["tools"] == {k: digest(v) for k, v in tools.items()}, "changed tools")
    raw["end_load"] = os.getloadavg()
    raw["summary"] = summarize(raw["runs"])
    with args.out.open("x") as f:
        print(json.dumps(raw, indent=2, sort_keys=True), file=f)


if __name__ == "__main__":
    main()
