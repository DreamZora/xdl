"""Bounded preflight for the four outstanding stage 77 timings."""
from collections import Counter
import os
from pathlib import Path
import platform
import time

from ..stage74edits.rc.quiet import groups, load, occupied, ticks

# Conservative screening. The names alone cannot establish host exclusivity.
BUILD = frozenset(("rustc", "cargo", "xmake", "ninja", "make", "gcc", "g++", "cc1", "cc1plus",
                   "clang", "clang++", "ld", "ld.lld", "yosys", "yosys-abc", "vvp", "iverilog",
                   "verilator", "verilator_bin", "nextpnr-ice40", "nextpnr-ecp5", "sta"))


def sample():
    commands = Counter()
    failures = 0
    for path in Path("/proc").glob("[0-9]*/comm"):
        try:
            name = path.read_text(errors="replace").strip()
        except (FileNotFoundError, ProcessLookupError):
            continue
        except OSError:
            failures += 1
            continue
        if name in BUILD or name.startswith(("clang-", "gcc-", "g++-")):
            commands[name] += 1
    return dict(load1=os.getloadavg()[0], processes=dict(commands), unreadable=failures)


def choose(env):
    cpus, windows = env["available"], env["windows"]
    if len(windows) != 3 or any(len(w["samples"]) != 5 or w["seconds"] < 5 for w in windows):
        raise ValueError("expected three consecutive five-second windows")
    eligible = []
    seen = set()
    for group in env["groups"]:
        if not group or not set(group) <= set(cpus) or seen.intersection(group):
            raise ValueError("invalid CPU topology")
        seen.update(group)
        entries = [w["ticks"][str(i)] for w in windows for i in group]
        if any(not 0 <= e["idle"] <= e["total"] or e["total"] <= 0 for e in entries):
            raise ValueError("invalid CPU ticks")
        worst = max(map(occupied, entries))
        eligible.append((worst, group))
    best, siblings = min(eligible, default=(1., []))
    samples = [s for w in windows for s in w["samples"]]
    reasons = []
    if any(s["processes"] for s in samples):
        reasons.append("concurrent-tools")
    if any(s["unreadable"] for s in samples):
        reasons.append("incomplete-process-survey")
    if any(s["load1"] >= len(cpus)/4 for s in samples):
        reasons.append("host-load")
    # Compare integer tick counts so exactly ten percent cannot pass through rounding.
    if not siblings or any(10*w["ticks"][str(i)]["idle"] <= 9*w["ticks"][str(i)]["total"]
                           for w in windows for i in siblings):
        reasons.append("core-occupancy")
    return dict(reasons=reasons, cpu=None if reasons else siblings[0],
                best_group=siblings, worst_busy=best)


def preflight():
    available = sorted(os.sched_getaffinity(0))
    env = dict(available=available, groups=groups(set()), windows=[], kernel=platform.release(),
               python=platform.python_version(), clock_ticks=os.sysconf("SC_CLK_TCK"),
               cpu=next(x.split(":", 1)[1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines()
                        if x.startswith("model name")))
    old = ticks()
    start = time.monotonic()
    for _ in range(3):
        samples = []
        for _ in range(5):
            time.sleep(1)
            samples.append(sample())
        current = ticks()
        now = time.monotonic()
        env["windows"].append(dict(seconds=now-start, samples=samples, ticks=load(old, current, available)))
        old, start = current, now
    return env
