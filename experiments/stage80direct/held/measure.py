"""Interleaved process, replay and saved-edit costs for the sealed exposure head."""
import argparse
from contextlib import ExitStack
import gzip
from hashlib import sha256
from itertools import permutations
import json
import os
from pathlib import Path
import platform
from subprocess import PIPE, Popen, check_output
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.stage80direct import ORIGINAL, prepare_snapshot
from experiments.stage80pre import judge
from xumi_tools.coverage import require

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[1]) / "held"
TOPS = {"explicit": judge.BASE, "select": HERE / "select/Exposure.xdl",
        "decode": HERE / "decode/Exposure.xdl"}
ORDERS = list(permutations(TOPS))
ROWS = list(judge.vectors())
INPUT = "".join(json.dumps({"inputs": row}) + "\n" for row in ROWS).encode()
COUNT = 101


def digest(data):
    return sha256(data).hexdigest()


def expected(swap=False, mask=False):
    rows = []
    for v in ROWS:
        word = bytearray(v["currents"].to_bytes(4, "little"))
        if swap:
            word[0], word[1] = word[1], word[0]
        rows.append(dict(v, currents=int.from_bytes(word, "little")))
    trace = []
    for i, ports in enumerate(judge.oracle(rows), 1):
        if not mask:
            ports = {k: p["value"] if p["known"] == (1 << judge.WIDTH[k]) - 1 else None
                     for k, p in ports.items()}
        trace.append(dict(after=ports, event=i))
    trace.append(dict(checked=0, engine="interpreter", events=48, status="ok"))
    return trace


def inputs():
    return dict(sources={k: digest(v.read_bytes()) for k, v in TOPS.items()},
                judge=digest(Path(judge.__file__).read_bytes()), vectors=digest(INPUT))


class Exposure:
    def __init__(self, compiler, directory, name, stack):
        self.source = TOPS[name].read_bytes()
        self.swap = judge.inject(self.source.decode(), "lamp_swap").encode()
        self.top = directory / name / "Exposure.xdl"
        self.top.parent.mkdir()
        library = str(directory / "candidate/std/coding.xdl")
        cli = [compiler, self.top]
        query = dict(version=1, top=str(self.top), events=str(directory / "events"),
                     no_source_comments=True, emit=["sv"])
        if name != "explicit":
            cli.extend(["--library", f"std.coding={library}"])
            query["libraries"] = {"std.coding": library}
        self.query = (json.dumps(query) + "\n").encode()
        self.emit = cli + ["--emit", "sv", "--no-source-comments"]
        self.sim = cli + ["--events", "-", "--known-bits"]
        self.mask = expected(mask=True)
        self.trace = {self.swap: expected(swap=True), self.source: expected()}
        self.sv = {}
        for src in (self.swap, self.source):
            self.top.write_bytes(src)
            self.sv[src] = check_output(self.emit, timeout=15).decode()
        self.session = stack.enter_context(Popen([compiler, "--session-v1"], stdin=PIPE,
                                                 stdout=PIPE))
        stack.callback(self.session.kill)
        self.metadata = dict(sv_bytes=len(self.sv[self.source].encode()),
                             sv=digest(self.sv[self.source].encode()),
                             swap_sv=digest(self.sv[self.swap].encode()))
        self.edit("first")

    def edit(self, action):
        src = self.swap if action == "swap" else self.source
        start = perf_counter_ns()
        self.top.write_bytes(src)
        self.session.stdin.write(self.query)
        self.session.stdin.flush()
        reply = json.loads(self.session.stdout.readline())
        require(reply.pop("trace") == self.trace[src], f"bad replay {action}")
        require(reply.pop("artifacts") == {"sv": self.sv[src]}, f"bad SV {action}")
        elapsed = perf_counter_ns() - start
        require(reply == self.metadata.setdefault(action, reply), "unstable invalidation")
        return elapsed

    def cold(self, mode, peak):
        cmd = self.emit if mode == "emit" else self.sim
        if peak:
            log = self.top.with_suffix(".rss")
            cmd = ["/usr/bin/time", "-o", log, "-f", "%M", *cmd]
        start = perf_counter_ns()
        out = check_output(cmd, input=INPUT if mode == "sim" else None, timeout=15)
        elapsed = perf_counter_ns() - start
        if mode == "emit":
            require(out.decode() == self.sv[self.source], "cold SV mismatch")
        else:
            require([json.loads(line) for line in out.splitlines()] == self.mask,
                    "known-bits replay mismatch")
        return int(log.read_text()) if peak else elapsed

    def sample(self):
        return dict(emit_ns=self.cold("emit", False), sim_ns=self.cold("sim", False),
                    swap_ns=self.edit("swap"), restore_ns=self.edit("restore"),
                    same_ns=self.edit("same"), emit_kib=self.cold("emit", True),
                    sim_kib=self.cold("sim", True))


def collect(compiler):
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        directory = Path(tmp)
        lib = prepare_snapshot(ORIGINAL, directory / "candidate")
        (directory / "events").write_bytes(INPUT)
        cases = {k: Exposure(compiler, directory, k, stack) for k in TOPS}
        samples = [{k: cases[k].sample() for k in ORDERS[i % len(ORDERS)]}
                   for i in range(COUNT)]
        for case in cases.values():
            case.session.stdin.close()
            require(case.session.wait(timeout=15) == 0, "session failed")
        return dict(inputs=inputs(), xdl=digest(compiler.read_bytes()), library=lib,
                    python=platform.python_version(), cpu=sorted(os.sched_getaffinity(0)),
                    host=platform.platform(), load_end=os.getloadavg(),
                    results={k: v.metadata for k, v in cases.items()}, samples=samples)


def report(data):
    samples = data["samples"]
    require(data["inputs"] == inputs() and len(samples) == COUNT, "wrong sample inputs")
    with TemporaryDirectory() as tmp:
        require(data["library"] == prepare_snapshot(ORIGINAL, Path(tmp) / "candidate"),
                "wrong candidate")
    keys = "emit_ns sim_ns swap_ns restore_ns same_ns emit_kib sim_kib".split()
    for i, sample in enumerate(samples):
        require(tuple(sample) == ORDERS[i % len(ORDERS)], "wrong order")
        for row in sample.values():
            require(set(row) == set(keys) and all(type(v) is int and v > 0
                                                  for v in row.values()), "wrong cost")
    for k, size in zip(TOPS, (1, 5, 6), strict=True):
        result = data["results"][k]
        modules = result["first"]["rebuilt"]
        require(len(set(modules)) == len(modules) == size and modules[-1] == "Exposure",
                f"{k} specializations")
        for action in ("first", "swap", "restore", "same"):
            n = {"same": size, "first": 0}.get(action, size - 1)
            require(result[action] == dict(ok=True, version=1, top="Exposure",
                    plan_reused=action == "same", timing_rebound=action != "same",
                    reused=modules[:n], rebuilt=modules[n:]), f"{k} {action} invalidation")
        print(k, result["sv_bytes"], "bytes")
        for key in keys:
            unit = 1e6 if key.endswith("_ns") else 1
            vals = sorted(row[k][key] / unit for row in samples)
            print(key.split("_")[0], "ms" if unit > 1 else "KiB",
                  "P05/P50/P95", " / ".join(f"{vals[i]:.3f}" for i in (5, 50, 95)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, help="collect with this binary")
    parser.add_argument("--file", type=Path, default=HERE / "cost.json.gz")
    args = parser.parse_args()
    if args.compiler:
        result = collect(args.compiler)
        report(result)
        with args.file.open("xb") as out:
            out.write(gzip.compress(json.dumps(result).encode(), mtime=0))
    else:
        report(json.loads(gzip.decompress(args.file.read_bytes())))
