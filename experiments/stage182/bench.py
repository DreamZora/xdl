"""Measure edits to an independent leaf beside a fully exercised delay bank."""
import argparse
from collections import defaultdict, deque
from contextlib import contextmanager, ExitStack
from itertools import permutations
import json
from math import ceil, exp, floor, log, sqrt
import os
from pathlib import Path
import platform
from random import Random
from resource import getrusage, RUSAGE_CHILDREN
from shutil import copy
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..evidence_output import new_report, save_report
from ..orc.measure import encoded

HERE = Path(__file__).resolve().parent
ORDERS = list(permutations("abr"))
LIBS = ["history.xum", "hold_bit.xum", "tagger.xum"]
SHORT = 64
LONG = 16384
ROUNDS = 7
EDITS = 101
TOP = """module branches(in clk:clock, in rst:bit, in advance:uint[32], in data:uint[32],
                out delayed:uint[32], out tag:uint[32]) {
    sync rising(clk) reset high(rst) {
        inst window = history[W=32, D=DEPTH](clk=clk, rst=rst, advance=advance, data=data)
        inst side = tagger(x=data)
        drive delayed = window.delayed
        drive tag = side.y
    }
}
"""


def tagger(index):
    return f"module tagger(in x:uint[32], out y:uint[32]) {{ drive y = x ^ {1000+index} }}\n"


def require(valid, why):
    if not valid:
        raise ValueError(why)


def vectors(depth, index, count):
    # The tag is combinational: this row's input applies to both observations.
    rng = Random(182)
    lanes = [deque([0] * depth, maxlen=depth) for _ in range(32)]
    output = 0
    for step in range(count):
        reset = int(step % 4096 == 0)
        advance = 0xffffffff if step < 65 else rng.getrandbits(32)
        data = 1 << (step - 1) if 1 <= step <= 32 else rng.getrandbits(32)
        tag = data ^ (1000 + index)
        row = dict(inputs=dict(rst=reset, advance=advance, data=data))
        if step:
            row["before"] = dict(delayed=output, tag=tag)
        for bit, queue in enumerate(lanes):
            if reset:
                queue.extend([0] * depth)
            elif advance & (1 << bit):
                queue.append((data >> bit) & 1)
        output = sum(queue[0] << bit for bit, queue in enumerate(lanes))
        yield row | dict(expect=dict(delayed=output, tag=tag))


def observations(rows, engine):
    for i, r in enumerate(rows, 1):
        yield encoded(dict(sample=i, before=r.get("before"), after=r["expect"]))
    yield encoded(dict(checked=len(rows), samples=len(rows), engine=engine, status="ok"))


class Work:
    def __init__(self, root, depth, engine, edits):
        self.path = root / f"{depth}-{engine}"
        self.path.mkdir()
        self.depth, self.engine, self.edits = depth, engine, edits
        self.top = "branches.xum"
        (self.path / self.top).write_text(TOP.replace("DEPTH", str(depth)))
        for name in LIBS[:2]:
            copy(HERE.parent / "stage111" / "design" / name, self.path / name)
        (self.path / LIBS[2]).write_text(tagger(0))
        (self.path / "case.json").write_bytes(encoded(dict(sources=[self.top, *LIBS], params={})))
        self.traces = {}
        initial = list(vectors(depth, 0, LONG))
        self.add("short", initial[:SHORT])
        self.add("long", initial)
        for i in range(1, edits + 1):
            self.add(f"edit{i}", list(vectors(depth, i, SHORT)))
        if depth == 32:
            require(initial[32]["expect"]["delayed"] == 1, "single hot lane")
            bad = initial[32] | dict(expect=initial[32]["expect"] | dict(delayed=0))
            prefix = b"".join(encoded(r) for r in initial[:32])
            (self.path / "fault").write_bytes(prefix + encoded(bad) + b"{broken\n")

    def add(self, name, rows):
        (self.path / name).write_bytes(b"".join(encoded(r) for r in rows))
        self.traces[name] = b"".join(observations(rows, self.engine))

    def request(self, arm, name, index=0):
        opts = dict(incremental=True) if arm == "b" else dict(edit_history=True)
        if index:
            opts["overlays"] = {str(self.path / LIBS[2]): tagger(index)}
        return encoded(dict(version=1, top=self.top, libs=LIBS, sim=name,
                            engine=self.engine, **opts))

    def check(self, arm, name, raw, hit):
        fields, marker, trace = raw.partition(b',"trace":[')
        require(marker and trace.endswith(b"]}\n"), (name, raw[:500]))
        reply = json.loads(fields + b"}")
        if name == "fault":
            diag = reply["diagnostic"]
            event = diag["event"]
            require(not reply["ok"] and diag["code"] == "E_MISMATCH"
                    and event["index"] == 33 and event["phase"] == "after"
                    and event["signal"] == "delayed" and event["expected"] == 0
                    and event["actual"] == 1 and diag["secondary"]["line"] == 33, diag)
            expected = self.traces["short"].splitlines()[:32]
        else:
            require(reply["ok"] and reply["plan_reused"] is hit
                    and reply["edit"]["engine"] == self.engine, reply)
            expected = self.traces[name].splitlines()
        require(trace[:-3] == b",".join(expected), (self.engine, arm, name, "trace differs"))
        if arm == "b" and name.startswith("edit"):
            fragments = reply["edit"]["fragments"]
            bank = f"history$W$32$D${self.depth}"
            require(set(fragments["reused"]) == {bank, "hold_bit"}
                    and "tagger" in fragments["compiled"]
                    and fragments["instances"]["hold_bit"] == 32 * self.depth, fragments)
            return fragments
        return None


def usage():
    child = getrusage(RUSAGE_CHILDREN)
    return round((child.ru_utime + child.ru_stime) * 1e9)


def cli(work, exe):
    command = [exe, work.top]
    for lib in LIBS:
        command += ["--lib", lib]
    command += ["--engine", work.engine, "--sim", "short"]
    cpu = usage()
    start = perf_counter_ns()
    run = subprocess.run(command, cwd=work.path, capture_output=True, timeout=120)
    stats = dict(wall=perf_counter_ns() - start, cpu=usage() - cpu)
    require(run.returncode == 0 and not run.stderr and run.stdout == work.traces["short"],
            ("CLI output", run.stderr[:500]))
    return stats


def kernel(work, exe, orc_build):
    args = [exe, "case.json", "long"]
    args += [work.engine, "2"] if orc_build else ["--repeat"]
    run = subprocess.run(args, cwd=work.path, capture_output=True, timeout=120)
    require(run.returncode == 0, ("kernel", run.stderr[:500]))
    if orc_build:
        report = json.loads(run.stderr)
        require(report["engine"] == work.engine and report["samples"] == LONG
                and not report["instrumented"] and run.stdout == work.traces["long"] * 2,
                "engine_reuse trace")
        cold, warm = report["runs"]
        require(not cold["reused"] and warm["reused"], "kernel did not reuse the model")
        return dict(kernel=warm["kernel_ns"], init=cold["init_ns"], prepare=report["prepare_ns"])
    cold, warm = json.loads(run.stdout)["shared"]
    for trial in [cold, warm]:
        require(not trial["instrumented"] and trial["samples"] == LONG
                and trial["encoded_bytes"] == len(work.traces["long"]), "profile_replay trace")
    return dict(kernel=warm["kernel_ns"], init=cold["model_ns"])


@contextmanager
def session(work, exe, code):
    start = perf_counter_ns()
    with subprocess.Popen([exe, "--session-v1"], cwd=work.path, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            yield proc, start
            output, err = proc.communicate(timeout=30)
            require(proc.returncode == code and not output and not err, (proc.returncode, err[:500]))
        finally:
            if proc.poll() is None:
                proc.kill()


def scheduler(pid):
    cpu, wait, _ = Path(f"/proc/{pid}/schedstat").read_text().split()
    return int(cpu), int(wait)


def request(work, proc, arm, name, hit, index=0, launch=None):
    data = work.request(arm, name, index)
    cpu, wait = scheduler(proc.pid)
    start = perf_counter_ns()
    proc.stdin.write(data)
    proc.stdin.flush()
    raw = proc.stdout.readline()
    end = perf_counter_ns()
    cpu2, wait2 = scheduler(proc.pid)
    lines = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
    peak = next(int(line.split()[1]) for line in lines if line.startswith("VmHWM:"))
    stats = dict(wall=end - start, cpu=cpu2 - cpu, wait=wait2 - wait,
                 peak_kib=peak, reply_bytes=len(raw))
    if launch is not None:
        stats["launch_to_reply"] = end - launch
    if launch is not None or index == work.edits:
        # Already collected above, outside the timed request. A current
        # resident breakdown is not the historical high-water mark.
        stats["resident_kib"] = {
            line.split(":")[0]: int(line.split()[1])
            for line in lines if line.startswith(("RssAnon:", "RssFile:", "RssShmem:"))
        }
    detail = work.check(arm, name, raw, hit)
    if detail:
        stats["fragments"] = detail
    return stats


def measure(work, programs, window, orc_build):
    def record(phase, i, arm, pos, stats):
        return dict(window=window, depth=work.depth, engine=work.engine, phase=phase,
                    trial=i + 1, arm=arm, position=pos, **stats)

    if work.depth == 32:
        for i in range(ROUNDS):
            for pos, arm in enumerate(ORDERS[(i + window) % 6]):
                exe, probe = programs[arm]
                yield record("cli", i, arm, pos, cli(work, exe))
                with session(work, exe, 1) as (proc, launch):
                    for phase, name in [("first", "short"), ("hot", "short"),
                                        ("long", "long"), ("fault", "fault"),
                                        ("repair", "short")]:
                        stats = request(work, proc, arm, name, phase != "first",
                                        launch=launch if phase == "first" else None)
                        yield record(phase, i, arm, pos, stats)
                yield record("probe", i, arm, pos, kernel(work, probe, orc_build))
            print(work.engine, "window", window, "cold round", i + 1, flush=True)

    with ExitStack() as stack:
        live = {}
        for arm in ORDERS[window]:
            proc, _ = stack.enter_context(session(work, programs[arm][0], 0))
            request(work, proc, arm, "short", False)
            live[arm] = proc
        for i in range(work.edits):
            for pos, arm in enumerate(ORDERS[(i + window) % 6]):
                stats = request(work, live[arm], arm, f"edit{i+1}", False, index=i+1)
                yield record("edit", i, arm, pos, stats)


def stats(values):
    return dict(p50=median(values), p95=sorted(values)[ceil(.95 * len(values)) - 1],
                maximum=max(values))


def payback(first, repeat):
    extra = median(first[1]) - median(first[0])
    saving = median(repeat[0]) - median(repeat[1])
    return dict(extra_ns=extra, saving_ns=saving,
                reuses=max(0, floor(extra / saving) + 1) if saving > 0 else None)


def report(rows):
    groups = defaultdict(lambda: defaultdict(dict))
    for row in rows:
        for metric in ("wall", "cpu", "launch_to_reply", "peak_kib", "kernel", "init", "prepare"):
            if metric in row:
                key = (row["window"], row["engine"], row["depth"], row["phase"], metric)
                trial = groups[key][row["trial"]]
                require(row["arm"] not in trial, ("duplicate", key))
                trial[row["arm"]] = row[metric]

    summary = []
    durations = {}
    for key, trials in groups.items():
        window, engine, depth, phase, metric = key
        expected = EDITS if phase == "edit" and (engine == "interpreter" or depth == 1) else ROUNDS
        require(set(trials) == set(range(1, expected + 1))
                and all(set(t) == set("abr") for t in trials.values()), key)
        readings = {k: [v[k] for v in trials.values()] for k in "abr"}
        a, b, r = (readings[k] for k in "abr")
        baseline = [sqrt(x*y) for x, y in zip(a, r)]
        arm_stats = {k: stats(v) for k, v in readings.items()}
        arm_stats["baseline"] = stats(baseline)
        # A zero scheduler reading or a probe with no packing has no ratio.
        change = noise = None
        if all(a) and all(r) and all(b):
            change = median(v / u for u, v in zip(baseline, b)) - 1
            noise = exp(median(abs(log(x/y)) for x, y in zip(a, r))) - 1
        summary.append(dict(window=window, engine=engine, depth=depth, phase=phase, metric=metric,
                            count=len(b), arms=arm_stats, change=change, noise=noise))
        if depth == 32 and (metric == "launch_to_reply"
                            or metric == "wall" and phase in ("long", "edit")):
            durations[window, engine, phase] = baseline, b
        if change is not None:
            print(*key, round(median(baseline)), round(median(b)),
                  f"{change:+.1%} (noise {noise:.1%})")

    crossover = []
    for (window, engine, phase), repeat in durations.items():
        if phase == "first":
            continue
        first = durations[window, engine, "first"]
        crossover.append(dict(window=window, engine=engine, phase=phase,
                              compare="candidate_vs_baseline", **payback(first, repeat)))
        if engine == "orc":
            first_interpreter = durations[window, "interpreter", "first"][1]
            warm_interpreter = durations[window, "interpreter", phase][1]
            crossover.append(dict(window=window, engine=engine, phase=phase,
                                  compare="candidate_orc_vs_candidate_interpreter",
                                  **payback((first_interpreter, first[1]),
                                            (warm_interpreter, repeat[1]))))
    return dict(summary=summary, estimated_crossovers=crossover)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--base-rev", required=True)
    parser.add_argument("--candidate-rev", required=True)
    parser.add_argument("--out", required=True, type=new_report)
    parser.add_argument("--orc", action="store_true")
    args = parser.parse_args()
    cpus = sorted(os.sched_getaffinity(0))
    require(len(cpus) >= 2, "two logical CPUs required")
    records = []
    probe = "engine_reuse" if args.orc else "profile_replay"
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        programs = {}
        versions = {}
        for arm, source in [("a", args.baseline), ("b", args.candidate), ("r", args.baseline)]:
            exe = copy(source, root / arm)
            kernel_exe = copy(source.parent / "examples" / probe, root / f"{arm}-{probe}")
            programs[arm] = exe, kernel_exe
            versions[arm] = subprocess.check_output([exe, "--version"], text=True).strip()
        binary_bytes = {arm: Path(exe).stat().st_size for arm, (exe, _) in programs.items()}
        work = [Work(root, 32, "interpreter", EDITS)]
        if args.orc:
            work.extend((Work(root, 32, "orc", ROUNDS), Work(root, 1, "orc", EDITS)))
        for i, cpu in enumerate((cpus[0], cpus[-1])):
            os.sched_setaffinity(0, {cpu})
            for case in reversed(work) if i else work:
                records.extend(measure(case, programs, i, args.orc))
    result = dict(baseline=args.base_rev, candidate=args.candidate_rev, versions=versions,
                  probe=probe, cpus=[cpus[0], cpus[-1]], uname=list(platform.uname()),
                  python=platform.python_version(), binary_bytes=binary_bytes,
                  units="ns, except *_kib and *_bytes",
                  rustc=subprocess.check_output(["rustc", "-V"], text=True).strip(),
                  short_samples=SHORT, long_samples=LONG, rows=records, **report(records))
    save_report(args.out, json.dumps(result, sort_keys=True, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
