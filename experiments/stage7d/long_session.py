"""One --session-v1 across edits, compared to a new process for every snapshot.

Both timers include applying the same changes in separate work trees, closing
files, request serialization and decoding the reply. Cold includes process
launch, warm starts before step 0. Comparison, /proc reads and teardown
are outside the timers. This benchmark requires Linux and an ordinary build.
"""

import argparse
import csv
from dataclasses import dataclass, replace
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..stage5.runner import edit
from ..stage7a.oracle import COUNTER, EXAMPLES, LANE, PAIR, pair_vectors
from ..stage7a.session import definitions, request
from ..stage7b.session import check_output, check_target
from .edits import finish, launch
from .interactive import percentiles
from .measure import digest, version
from .summary import line, table

EMIT = ["ir", "v", "sv", "timing"]
FAULT = 4
CACHE = ("rebuilt", "reused", "timing_rebound", "plan_reused")
FIELDS = ("step", "edit", "first", "snapshot_sha256", "outcome", "samples",
          "fault_index", "phase", *CACHE, "response_sha256",
          "cold_ns", "warm_ns", "rss_kib", "hwm_kib")
# Primary location, secondary location, instance and effective parameters.
CONTEXT = {
    "E_IO": (("Moved.xum", 1), None, None, {}),
    "E_MODULE": (("Pair.xum", 7), None, "Pair.inv", {}),
    "E_NAME": (("Moved.xum", 8), ("Lane.xum", 5), "Pair.narrow.counter", {"W": 8}),
    "E_TIMING_CONFLICT": (("wide.xumt", 2), ("Pair.xumt", 2), "Pair.narrow", {"W": 8}),
    "E_MISMATCH": (("Pair.xum", 10), ("run.jsonl", FAULT), "Pair", {"W": 8}),
}
INVERT = "module Invert(in x: bit, out y: bit) { drive y = !x }\n"


def encode(value):
    # Compare IR numbers with their types, not Python's True == 1.
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True)
class Snapshot:
    files: dict
    width: int = 4
    count: int = 32
    invert: bool = False
    stride: int = 1
    leaf: str = "Counter.xum"

    def vectors(self, phase, engine=None):
        text, trace = [], []
        mismatch = None
        for i, (pins, after, old) in enumerate(pair_vectors(self.width, self.stride, self.invert), 1):
            if i > self.count:
                break
            row = dict(inputs=pins, expect=after.copy())
            if i > 1:
                row["before"] = old.copy()
            if phase and i in (FAULT, FAULT + 1):
                # Two failures in one stream. No reply for the second fault.
                observed = row["before" if phase == "before" else "expect"]
                actual = observed["a"]
                observed["a"] ^= 1
                if i == FAULT:
                    mismatch = dict(kind="sample", index=i, phase=phase, signal="a",
                                    inputs=pins, expected=actual ^ 1, actual=actual)
            text.append(encode(row) + "\n")
            if not mismatch:
                trace.append(dict(sample=i, before=old if i > 1 else None, after=after))
        if not mismatch:
            trace.append(dict(engine=engine or "interpreter", status="ok",
                              checked=self.count, samples=self.count))
        return "".join(text), trace, mismatch

    def inputs(self, phase, engine=None):
        vectors, trace, mismatch = self.vectors(phase, engine)
        libs = ["Lane.xum", self.leaf]
        if "Invert.xum" in self.files:
            libs.append("Invert.xum")
        message = dict(version=1, top="Pair.xum", libs=libs, params=dict(W=self.width), emit=EMIT,
                       timing=["Pair.xumt", "wide.xumt"], sim="run.jsonl")
        if engine is not None:
            message["engine"] = engine
        return self.files | {"run.jsonl": vectors}, message, trace, mismatch


@dataclass(frozen=True)
class Step:
    label: str
    snapshot: Snapshot
    rebuilt: frozenset[str] | set[str] = frozenset()
    outcome: str = "ok"
    timing: bool = False
    phase: str = ""

    def cache(self, cold):
        if self.outcome != "ok":
            return {}
        active = definitions(self.snapshot.width)
        if self.snapshot.invert:
            active.add("Invert")
        changed = active if cold else self.rebuilt
        return dict(rebuilt=sorted(changed), reused=sorted(active - changed),
                    timing_rebound=bool(changed or self.timing), plan_reused=not changed)


def sequence(rounds):
    """Every round starts from the prior round's final successful build."""
    top, leaf = PAIR.read_text(), COUNTER.read_text()
    board = (EXAMPLES / "timing/Pair.xumt").read_text()
    wide = (EXAMPLES / "timing/wide.xumt").read_text()
    invert = edit(top, "inst narrow", "inst inv = Invert(x = en_a)\n        inst narrow")
    invert = edit(invert, "run = en_a", "run = inv.y")
    active = definitions(8)
    initial = Snapshot({"Pair.xum": top, "Lane.xum": LANE.read_text(), "Counter.xum": leaf,
                        "Pair.xumt": board, "wide.xumt": wide})
    yield Step("initial", initial, definitions(4))
    for r in range(rounds):
        s = replace(initial, width=8)
        yield Step("parameter", s, active - {"Lane$W$8", "Counter$W$8"})
        s = replace(s, count=33 + r % 12)
        yield Step("stimulus", s)
        budget = edit(board, "max 0.6ns", "max 0.7ns")
        s = replace(s, files=s.files | {"Pair.xumt": budget})
        yield Step("budget", s, timing=True)
        narrow = edit(wide, "Pair.wide", "Pair.narrow")
        s = replace(s, files=s.files | {"wide.xumt": narrow})
        yield Step("retarget", s, timing=True)
        conflict = edit(narrow, "10ns", "11ns")
        yield Step("conflict", replace(s, files=s.files | {"wide.xumt": conflict}),
                   outcome="E_TIMING_CONFLICT")
        yield Step("fix_clock", s)
        moved = f"// revision {r}\n" + leaf
        s = replace(s, files=s.files | {s.leaf: moved})
        yield Step("comment", s, active)
        renamed = s.files.copy()
        renamed["Moved.xum"] = renamed.pop(s.leaf)
        s = replace(s, files=renamed, leaf="Moved.xum")
        yield Step("rename", s, active)
        missing = renamed.copy()
        del missing[s.leaf]
        yield Step("delete", replace(s, files=missing), outcome="E_IO")
        yield Step("restore", s)
        s = replace(s, files=s.files | {"Pair.xum": invert, "Invert.xum": INVERT}, invert=True)
        yield Step("add_dependency", s, {"Pair", "Invert"})
        double = edit(moved, "count +% 1", "count +% 2")
        s = replace(s, files=s.files | {s.leaf: double}, stride=2)
        yield Step("leaf", s, active)  # Independent Invert must be reused.
        broken = edit(double, "count +% 2", "missing_pin")
        yield Step("name", replace(s, files=s.files | {s.leaf: broken}), outcome="E_NAME")
        yield Step("fix_name", s)
        for phase in ("before", "after"):
            yield Step(phase, s, outcome="E_MISMATCH", phase=phase)
            yield Step("fix_" + phase, s)
        removed = s.files.copy()
        del removed["Invert.xum"]
        yield Step("missing_module", replace(s, files=removed), outcome="E_MODULE")
        s = replace(s, files=removed | {"Pair.xum": top}, invert=False)
        yield Step("remove_dependency", s, {"Pair"})
        s = replace(s, files=missing | {"Counter.xum": leaf}, leaf="Counter.xum", stride=1)
        yield Step("undo_leaf", s, active)
        s = replace(s, files=s.files | {"Pair.xumt": board})
        yield Step("undo_budget", s, timing=True)
        s = replace(s, files=initial.files)
        yield Step("undo_target", s, timing=True)
        yield Step("undo_parameter", replace(s, width=4), {"Pair", "Lane$W$4", "Counter$W$4"})
        yield Step("undo_stimulus", initial)


def apply(work, previous, files):
    removed = previous.keys() - files.keys()
    added = files.keys() - previous.keys()
    if len(removed) == len(added) == 1:
        old, new = next(iter(removed)), next(iter(added))
        if previous[old] == files[new]:
            (work / old).rename(work / new)
            removed = set()
            previous = previous | {new: files[new]}
    for path in removed:
        (work / path).unlink()
    for path, text in files.items():
        if previous.get(path) != text:
            (work / path).write_text(text)


def check(step, reply, trace, mismatch, cold):
    ok = step.outcome == "ok"
    if reply["ok"] is not ok or encode(reply["version"]) != "1":
        raise ValueError(f"expected {step.outcome}, got {reply.get('diagnostic')}")
    if not ok:
        keys = {"ok", "version", "diagnostic"} | ({"trace"} if mismatch else set())
        diagnostic = reply["diagnostic"]
        if (set(reply) != keys or diagnostic["code"] != step.outcome or not diagnostic["message"]
                or encode(diagnostic["event"]) != encode(mismatch)
                or (mismatch and encode(reply["trace"]) != encode(trace))):
            raise ValueError(f"unexpected failure fields, prefix or first error: {diagnostic}")

        def source(span):
            return None if span is None else (span["file"], span["line"])

        actual = (source(diagnostic["primary"]), source(diagnostic["secondary"]),
                  diagnostic["instance"], diagnostic["params"])
        if encode(actual) != encode(CONTEXT[step.outcome]):
            raise ValueError(f"missing instance or source context: {diagnostic}")
        return reply

    expected = step.cache(cold)
    for key, value in expected.items():
        actual = sorted(reply[key]) if isinstance(value, list) else reply[key]
        if encode(actual) != encode(value):
            raise ValueError(f"{key}: expected {value}, got {actual}")
    artifacts = reply["artifacts"]
    if (reply["top"] != "Pair" or "diagnostic" in reply or set(artifacts) != set(EMIT)
            or encode(reply["trace"]) != encode(trace)):
        raise ValueError("unexpected artifacts or replay")
    s = step.snapshot
    check_output(artifacts, "17/10" if "0.7ns" in s.files["Pair.xumt"] else "8/5", s.width)
    check_target(artifacts, "Pair.narrow" if "narrow" in s.files["wide.xumt"] else "Pair.wide")
    definitions_ir = artifacts["ir"]["definitions"]
    leaf = definitions_ir[f"Counter$W${s.width}"]
    location = 2 if s.files[s.leaf].startswith("//") else 1
    if (set(definitions_ir) != set(expected["rebuilt"] + expected["reused"])
            or leaf["source"] != s.leaf or leaf["at"]["line"] != location
            or any(f"xumi:{s.leaf}:{location}:8" not in artifacts[fmt] for fmt in ("sv", "v"))):
        raise ValueError("stale definitions or source mapping")
    return {k: v for k, v in reply.items() if k not in expected}


def identity(i, step, files, message):
    cache = {k: encode(v) for k, v in step.cache(False).items()}
    samples = step.snapshot.count if step.outcome == "ok" else (FAULT-1 if step.phase else 0)
    return dict(step=i, edit=step.label, first=("cold", "warm")[i % 2],
                snapshot_sha256=sha256(encode([files, message]).encode()).hexdigest(),
                outcome=step.outcome, samples=samples, phase=step.phase,
                fault_index=FAULT if step.phase else "", **cache)


def rows(binary, rounds, engine=None):
    command = [binary, "--session-v1"]
    with TemporaryDirectory() as tmp:
        work = {mode: Path(tmp) / mode for mode in ("cold", "warm")}
        for path in work.values():
            path.mkdir()
        previous = {}
        with launch(work["warm"], command) as warm:
            try:
                for i, step in enumerate(sequence(rounds)):
                    files, message, trace, mismatch = step.snapshot.inputs(step.phase, engine)
                    row = identity(i, step, files, message)
                    order = ("cold", "warm") if row["first"] == "cold" else ("warm", "cold")
                    results = {}
                    for mode in order:
                        start = perf_counter_ns()
                        apply(work[mode], previous, files)
                        if mode == "cold":
                            with launch(work[mode], command) as fresh:
                                try:
                                    reply = request(fresh, **message)
                                    stop = perf_counter_ns()
                                    finish(fresh, int(step.outcome != "ok"))
                                finally:
                                    if fresh.poll() is None:
                                        fresh.kill()
                        else:
                            reply = request(warm, **message)
                            stop = perf_counter_ns()
                            status = Path(f"/proc/{warm.pid}/status").read_text().splitlines()
                            row.update(rss_kib=memory(status, "VmRSS"), hwm_kib=memory(status, "VmHWM"))
                        row[mode + "_ns"] = stop - start
                        try:
                            results[mode] = encode(check(step, reply, trace, mismatch, mode == "cold"))
                        except (ValueError, KeyError) as error:
                            raise ValueError(f"{i} {step.label} {mode}: {error}") from error
                    if results["warm"] != results["cold"]:
                        raise ValueError(f"{i} {step.label}: different cold/warm results")
                    previous = files
                    row["response_sha256"] = sha256(results["warm"].encode()).hexdigest()
                    yield row
                finish(warm, 1)
            finally:
                if warm.poll() is None:
                    warm.kill()


def memory(status, label):
    value, = (s for s in status if s.startswith(label + ":"))
    return int(value.split()[1])


def measure(binary, rounds, path, engine=None):
    binary = binary.resolve(strict=True)
    cpu = next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
               if s.startswith("model name"))
    meta = dict(compiler=digest(binary), version=version(binary, "--version"), protocol=1, processor=cpu,
                rounds=rounds, cpus=sorted(os.sched_getaffinity(0)), kernel=platform.release(),
                python=platform.python_version())
    if engine is not None:
        meta["engine"] = engine
    data = list(rows(binary, rounds, engine))
    if meta["compiler"] != digest(binary):
        raise ValueError("compiler changed during measurement")
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)
    meta["csv_sha256"] = digest(path)
    path.with_suffix(".json").write_text(json.dumps(meta, indent=2) + "\n")


def validate(path):
    meta = json.loads(path.with_suffix(".json").read_text())
    engine = meta.get("engine")
    if "engine" in meta and engine not in ("interpreter", "orc"):
        raise ValueError("invalid session engine")
    rounds = meta["rounds"]
    if (rounds < 4 or rounds % 2 or meta["protocol"] != 1
            or not re.fullmatch("[0-9a-f]{64}", meta["compiler"])
            or meta["csv_sha256"] != digest(path)):
        raise ValueError("incomplete or unbalanced rounds, wrong protocol or invalid digest")
    with path.open(newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != list(FIELDS):
            raise ValueError("unexpected measurement columns")
        data = list(reader)
    previous_hwm = 0
    seen = {}
    for i, (row, step) in enumerate(zip(data, sequence(rounds), strict=True)):
        files, message, _, _ = step.snapshot.inputs(step.phase, engine)
        expected = identity(i, step, files, message)
        for key in expected.keys() | set(CACHE):
            if row[key] != str(expected.get(key, "")):
                raise ValueError(f"step {i}: invalid {key}")
        response = row["response_sha256"]
        hwm, rss = int(row["hwm_kib"]), int(row["rss_kib"])
        if (None in row or min(rss, int(row["cold_ns"]), int(row["warm_ns"])) <= 0
                or hwm < max(previous_hwm, rss) or not re.fullmatch("[0-9a-f]{64}", response)
                or seen.setdefault(row["snapshot_sha256"], response) != response):
            raise ValueError(f"step {i}: invalid timings, memory or inconsistent response")
        previous_hwm = hwm
    return data


def summary(path):
    print_summary(validate(path))


def print_summary(data):
    first, *edits = data
    table(["连续编辑", "次数", "新进程 P50 / P95 µs", "常驻 P50 / P95 µs"])
    for name, selected in [
        ("全部", edits),
        ("硬件重建", [r for r in edits if r["plan_reused"] == "false"]),
        ("计划复用", [r for r in edits if r["plan_reused"] == "true"]),
        ("构建或输入文件错误", [r for r in edits if r["outcome"] not in ("ok", "E_MISMATCH")]),
        ("重放首错", [r for r in edits if r["outcome"] == "E_MISMATCH"]),
    ]:
        times = []
        for field in ("cold_ns", "warm_ns"):
            p50, p95 = percentiles([int(r[field]) for r in selected])
            times.append(f"{p50/1000:.1f} / {p95/1000:.1f}")
        line(name, len(selected), *times)
    start = int(first["rss_kib"])
    end = int(edits[-1]["rss_kib"])
    print(f"\n常驻进程首次构建后 RSS {start} KiB，末次 {end} KiB，变化 {end-start:+d} KiB，"
          f"峰值 {edits[-1]['hwm_kib']} KiB。")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path)
    cli.add_argument("--engine", choices=("interpreter", "orc"))
    cli.add_argument("--rounds", type=int, default=6)
    out = cli.add_mutually_exclusive_group(required=True)
    out.add_argument("--csv", type=Path)
    out.add_argument("--summary", type=Path)
    args = cli.parse_args()
    if args.summary:
        return summary(args.summary)
    if (not args.compiler or args.rounds < 4 or args.rounds % 2 or args.csv.suffix != ".csv"):
        cli.error("require compiler, even rounds >= 4 and a .csv output")
    for target in (args.csv, args.csv.with_suffix(".json")):
        if target.exists() and target.samefile(args.compiler):
            cli.error("output would overwrite the compiler")
    measure(args.compiler, args.rounds, args.csv, args.engine)
    summary(args.csv)


if __name__ == "__main__":
    main()
