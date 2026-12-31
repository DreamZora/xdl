"""Run both approved windows. No compiler wrapper inside the timed loop."""
import argparse
from contextlib import ExitStack
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
from tempfile import TemporaryDirectory
from time import perf_counter_ns, time_ns

from xumi_tools.coverage import require
from ..editor.test_server import LspClient
from ..stage90reuse import CPU, MODES, PROGRAM, ROUNDS, digest, schedule, tree, update
from ..stage90reuse.__main__ import Watch
from . import Fixture


class Live:
    def __init__(self, stack, fixture, compiler, mode, rounds, measure_peak):
        self.client = c = LspClient()
        c.setUp()
        stack.callback(c.doCleanups)
        self.mode = mode
        self.trace = sha256()
        self.peak = 0
        self.events = []
        self.pid = None
        self.changes = fixture.changes(c.root, rounds)
        project = fixture.write(c.root)
        self.original = tree(c.root)
        private = Path(stack.enter_context(TemporaryDirectory()))
        self.binary = program = Path(shutil.copy2(compiler, private))
        require(digest(program) == PROGRAM, "compiler identity")
        self.log = None
        if measure_peak:
            self.log = private / "usage"
            command = ["/usr/bin/time", "-aq", "-f", "%M %x", "-o", str(self.log), str(program)]
            program = private / "peak"
            program.write_text('#!/bin/sh\nexec ' + shlex.join(command) + ' "$@"\n')
            program.chmod(0o700)
        else:
            self.watch = Watch(stack, program)
        c.start("--compiler-session", mode, "--project", project, compiler=program)
        for _ in fixture.inputs:
            self.edit("open")

    def edit(self, name):
        c = self.client
        step, uri, data, expected = next(self.changes)
        require(step == name, step)
        version = next(v for u, v, _ in expected if u == uri)
        text = data.decode()
        start = perf_counter_ns()
        if step == "open":
            c.open(uri, text)
        else:
            c.change(uri, version, dict(text=text))
        replies = [(u, v, c.diagnostics(u, v)) for u, v, _ in expected]
        c.assertEqual(replies, expected)
        elapsed = perf_counter_ns() - start
        update(self.trace, c.root, replies)
        if self.log is None:
            events = self.watch.drain()
            proc = Path(f"/proc/{c.proc.pid}")
            require(os.sched_getaffinity(c.proc.pid) == os.sched_getaffinity(0), "LSP affinity")
            if self.mode == "persistent":
                child, = map(int, (proc / f"task/{c.proc.pid}/children").read_text().split())
                require(self.pid in (None, child) and Path(f"/proc/{child}/exe").samefile(self.binary)
                        and os.sched_getaffinity(child) == os.sched_getaffinity(0), "compiler identity")
                self.pid = child
            self.events.append([events, self.pid])
            status = (proc / "status").read_text().splitlines()
            self.peak = max(self.peak, int(next(s for s in status if s.startswith("VmHWM:")).split()[1]))
        return elapsed

    def finish(self):
        require(next(self.changes, None) is None, "missing edit")
        self.client.shutdown()
        require(self.original == tree(self.client.root), "modified project on disk")
        if self.log is not None:
            measurements = [list(map(int, line.split())) for line in self.log.read_text().splitlines()]
            return dict(trace=self.trace.hexdigest(), rss_exit=measurements)
        return dict(mode=self.mode, server=self.client.proc.pid, trace=self.trace.hexdigest(),
                    events=self.events, shutdown=self.watch.drain(), editor_kib=self.peak)


def collect(compiler, system, index, rounds):
    fixture = Fixture(system)
    labels = list(reversed(MODES)) if index else list(MODES)
    start = time_ns()
    with ExitStack() as stack:
        services = {k: Live(stack, fixture, compiler, MODES[k], rounds, False) for k in labels}
        before = os.getloadavg()[0]
        rows = [[k, step, services[k].edit(step)] for k, step in schedule(index, rounds)]
        load = [before, os.getloadavg()[0]]
        runs = {k: client.finish() for k, client in services.items()}
    for k in labels:
        with ExitStack() as stack:
            probe = Live(stack, fixture, compiler, MODES[k], rounds, True)
            for label, step, _ in rows:
                if label == k:
                    probe.edit(step)
            runs[k]["memory"] = probe.finish()
    return dict(system=system, start=start, end=time_ns(), samples=rows, runs=runs, load=load,
                inputs={name: sha256(data).hexdigest() for name, data in fixture.files.items()})


def main():
    from .review import check, identities
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--rounds", type=int, choices=range(1, ROUNDS + 1), default=ROUNDS,
                        metavar="COUNT")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir()
    for index, core in enumerate(CPU):
        os.sched_setaffinity(0, {core})
        systems = ["r6c", "n4b"][::(1 if index == 0 else -1)]
        for system in systems:
            case = collect(args.compiler.resolve(strict=True), system, index, args.rounds)
            case.update(cpu=core, python=platform.python_version(), machine=platform.platform(),
                        sources=identities(), program=digest(args.compiler))
            name = args.out / f"{system}-{core}.json.gz"
            name.write_bytes(gzip.compress(json.dumps(case, separators=(",", ":")).encode(), mtime=0))
            print(name, check(case, system, index, args.rounds)["load"], flush=True)


if __name__ == "__main__":
    main()
