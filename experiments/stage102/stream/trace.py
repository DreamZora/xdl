"""Independent schedules, exact event checks, and bounded-memory long replay."""

from collections import Counter
import json
from pathlib import Path
import subprocess
from time import monotonic

from experiments.stage7a.runner import invoke
from experiments.stage8c.simulation import trace
from experiments.stage8c.structure import require
from .oracle import generate

HERE = Path(__file__).resolve().parent
ARCHIVE = HERE.parents[2] / "docs/measurements/stage-102/stream"
CASES = {"small": (4, 4), "large": (64, 16)}
TOP = "monitor.xdl"
ROOTS = ["--library-root", "sensor", "--library-root", "wire", "--library-root", "link"]
VECTORS = "events.jsonl"
OPTIONS = ["--events", VECTORS, "--batch-size", "128"]


def command(compiler, case, tag=8):
    bins, depth = CASES[case]
    return [compiler, TOP, *ROOTS, "-P", f"BINS={bins}", "-P", f"D={depth}", "-P", f"TAG={tag}"]


def calendar(work, case, mode):
    stats = {}
    expected = json.loads((ARCHIVE / "expected.json").read_text())[case][mode]
    rows = [] if mode != "long" else None
    events = generate(*CASES[case], 262144 if mode == "long" else 8192,
                      extra=mode == "local", tag_bits=9 if mode == "wide" else 8, stats=stats)
    with (work / VECTORS).open("w") as stream:
        for pins, outputs in events:
            if rows is not None:
                rows.append((pins, outputs))
            print(json.dumps(dict(inputs=pins, expect=outputs), separators=(",", ":")), file=stream)
    require(stats == expected, f"reference changed: {case} {mode}: {stats}")
    return rows, stats


def short(work, cmd, design, events, known=False):
    options = [*OPTIONS, "--known-bits"] if known else OPTIONS
    result = invoke(work, cmd, *options, timeout=90)
    trace(result, design, events, known, None)


def inspect_transfers(inputs, actual, counts):
    if not inputs["rst_n"]:
        return
    for src in "ab":
        if inputs["clk_" + src] and inputs["valid_" + src] and actual["ready_" + src]:
            counts["accepted_" + src] += 1
    if not inputs["clk_tx"] and actual["valid_tx"] and inputs["ready_tx"]:
        counts["bytes"] += 1
        if actual["last_tx"]:
            counts["delivered_" + "ab"[actual["source_tx"]]] += 1


def long_run(work, cmd, case):
    """Check each observed row, also tally actual pre-edge transfers before advancing."""
    _, stats = calendar(work, case, "long")
    counts, samples = Counter(), {}
    started = monotonic()
    with (work / VECTORS).open("rb") as vectors, (work / "errors").open("w+") as errors:
        with subprocess.Popen([*cmd, *OPTIONS], cwd=work, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=errors, env={"PATH": ""}) as proc:
            try:
                for n, line in enumerate(vectors, 1):
                    row = proc.stdout.readline()
                    if not row:
                        errors.seek(0)
                        raise ValueError(f"{case}: stopped before event {n}: {errors.read()[:400]}")
                    wanted = json.loads(line)
                    actual = json.loads(row)
                    require(actual == dict(event=n, after=wanted["expect"]), f"{case} event {n}: {actual}")
                    if n % 3 == 1:
                        before = actual["after"]
                    if n % 3 == 2:
                        inspect_transfers(wanted["inputs"], before, counts)
                    if n in (4096, stats["events"] // 2, stats["events"] - 4096):
                        status = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
                        samples[n] = {s.split(":")[0]: int(s.split()[1]) for s in status
                                      if s.startswith(("VmRSS:", "VmHWM:"))}
                    if n % 4096 == 0 and monotonic() - started > 300:
                        raise TimeoutError(f"{case}: long trace at event {n}")
                summary = json.loads(proc.stdout.readline())
                require(summary == dict(checked=n, events=n, engine="interpreter", status="ok")
                        and n == stats["events"] and not proc.stdout.readline(), str(summary))
                require(proc.wait(timeout=15) == 0 and errors.tell() == 0, "interpreter failed")
            finally:
                if proc.poll() is None:
                    proc.kill()
    observed = ("accepted_a", "accepted_b", "delivered_a", "delivered_b", "bytes")
    require(counts == {key: stats[key] for key in observed}, f"wire totals: {counts}")
    return dict(events=n, actual=counts, samples_kib=samples,
                replay_with_checker_s=round(monotonic() - started, 3))
