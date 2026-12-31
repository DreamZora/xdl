"""Collect paired live LSP edits. Use review.py to check and summarize both windows."""
import argparse
from contextlib import ExitStack
import ctypes
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
from select import select
import shlex
import shutil
from struct import iter_unpack
from tempfile import TemporaryDirectory
from time import perf_counter_ns, time_ns

from xumi_tools.coverage import require
from ..editor.test_server import LspClient
from . import (CPU, HERE, IMAGE, INPUTS, LEAF, MODES, PROGRAM, ROUNDS, STEPS, WORKSPACE,
               digest, expected_trace, issues, schedule, starts, statuses, tree, update)


class Watch:
    """IN_OPEN and IN_CLOSE_NOWRITE on one private executable per service."""

    def __init__(self, stack, path):
        libc = ctypes.CDLL(None, use_errno=True)
        self.fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        require(self.fd >= 0, "inotify_init1 failed")
        stack.callback(os.close, self.fd)
        self.watch = libc.inotify_add_watch(self.fd, os.fsencode(path), 0x30)
        require(self.watch >= 0, "inotify_add_watch failed")

    def drain(self):
        try:
            data = os.read(self.fd, 4096)
        except BlockingIOError:
            return ""
        events = []
        for wd, mask, cookie, length in iter_unpack("iIII", data):
            require(wd == self.watch and not cookie and not length and mask in (16, 32),
                    f"unexpected executable event {mask}")
            events.append("+" if mask == 32 else "-")
        return "".join(events)


class Service:
    def __init__(self, stack, compiler, mode, memory=False):
        self.mode = mode
        self.trace = sha256()
        self.client = LspClient()
        self.client.setUp()
        stack.callback(self.client.doCleanups)
        self.root = self.client.root
        shutil.copytree(WORKSPACE, self.root, dirs_exist_ok=True)
        private = Path(stack.enter_context(TemporaryDirectory()))
        self.binary = Path(shutil.copy2(compiler, private))
        require(digest(self.binary) == PROGRAM, "compiler copy")
        command = self.binary
        self.events = []
        self.child = None
        self.peak = 0
        self.memory = memory
        if memory:
            self.log = private / "usage"
            command = private / "measure"
            argv = ["/usr/bin/time", "-q", "-a", "-f", "%M %x", "-o", str(self.log),
                    str(self.binary)]
            command.write_text('#!/bin/sh\nexec ' + shlex.join(argv) + ' "$@"\n')
            command.chmod(0o700)
        else:
            self.watch = Watch(stack, self.binary)
        self.client.start("--compiler-session", mode, "--project", self.root / "xdl.toml",
                          compiler=command)
        self.pid = self.client.proc.pid
        self.versions = {}
        self.original = {name: (self.root / name).read_text() for name in INPUTS}
        self.bad = {LEAF: self.original[LEAF].replace(">= limit", ">= missing"),
                    IMAGE: self.original[IMAGE].replace("20", "zz")}
        for name in INPUTS:
            self.versions[(self.root / name).as_uri()] = 1
            self.edit(name, "open")

    def observe(self, step):
        events = self.watch.drain()
        # snapshot publishes diagnostics just before closing its child.
        if self.mode == "snapshot" and events == "+" and select([self.watch.fd], [], [], 2)[0]:
            events += self.watch.drain()
        require(events == starts(self.mode, step, not self.events),
                f"{self.mode}: unexpected compiler lifetime at {step}: {events!r}")
        proc = Path(f"/proc/{self.pid}")
        require(os.sched_getaffinity(self.pid) == os.sched_getaffinity(0), "server affinity")
        child = None
        if self.mode == "persistent":
            child, = map(int, (proc / f"task/{self.pid}/children").read_text().split())
            require(self.child in (None, child) and Path(f"/proc/{child}/exe").samefile(self.binary)
                    and os.sched_getaffinity(child) == os.sched_getaffinity(0), "wrong child")
            self.child = child
        status = (proc / "status").read_text().splitlines()
        hwm = int(next(row for row in status if row.startswith("VmHWM:")).split()[1])
        self.peak = max(self.peak, hwm)
        self.events.append([events, child])

    def change(self, step):
        return self.edit(LEAF if step.startswith("leaf") else IMAGE, step)

    def edit(self, name, step):
        uri = (self.root / name).as_uri()
        if step != "open":
            self.versions[uri] += 1
        text = self.bad[name] if step.endswith("_error") else self.original[name]
        expected = [(u, v, issues(step, self.root) if u == uri else [])
                    for u, v in sorted(self.versions.items())]
        start = perf_counter_ns()
        if step == "open":
            self.client.open(uri, text)
        else:
            self.client.change(uri, self.versions[uri], dict(text=text))
        sent = perf_counter_ns()
        replies = [(u, v, self.client.diagnostics(u, v)) for u, v, _ in expected]
        received = perf_counter_ns()
        self.client.assertEqual(replies, expected)
        end = perf_counter_ns()
        update(self.trace, self.root, replies)
        if not self.memory:
            self.observe(step)
        return [sent - start, received - start, end - start]

    def finish(self, rounds):
        self.client.shutdown()
        require(tree(self.root) == tree(WORKSPACE), "workspace changed")
        trace = self.trace.hexdigest()
        require(trace == expected_trace(rounds), "unexpected diagnostics")
        if self.memory:
            measurements = [list(map(int, line.split())) for line in self.log.read_text().splitlines()]
            require([rc for _, rc in measurements] == statuses(self.mode, rounds), "child exits")
            return dict(diagnostics=trace, kib_exit=measurements)
        tail = self.watch.drain()
        require(tail == ("-" if self.child else ""), "shutdown")
        return dict(mode=self.mode, pid=self.pid, diagnostics=trace, editor_kib=self.peak,
                    events=self.events, shutdown=tail)


def sample(compiler, index, cpu, rounds):
    os.sched_setaffinity(0, {cpu})
    start = time_ns()
    samples = []
    labels = list(reversed(MODES)) if index else list(MODES)
    with ExitStack() as stack:
        live = {k: Service(stack, compiler, MODES[k]) for k in labels}
        load = [os.getloadavg()[0]]
        for label, step in schedule(index, rounds):
            samples.append([label, step, *live[label].change(step)])
        load.append(os.getloadavg()[0])
        sessions = {k: s.finish(rounds) for k, s in live.items()}
    # GNU time is deliberately absent from every timed service.
    for k in labels:
        with ExitStack() as stack:
            probe = Service(stack, compiler, MODES[k], memory=True)
            for step in STEPS * rounds:
                probe.change(step)
            sessions[k]["memory"] = probe.finish(rounds)
    return dict(cpu=cpu, start_ns=start, end_ns=time_ns(), load=load, sessions=sessions,
                samples=samples)


def sources():
    return dict(editor=tree(Path("xumi_tools/editor"), "*.py"),
                project=tree(Path("xumi_tools/project"), "*.py"),
                driver=tree(HERE, "*.py"), workspace=tree(WORKSPACE),
                client=digest(HERE.parent / "editor/test_server.py"),
                baseline=digest(HERE.parent / "stage90editor/latency.py"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path)
    mode.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    require(digest(compiler) == PROGRAM, "expected RC2 static compiler")
    if args.quick:
        sample(compiler, 0, min(os.sched_getaffinity(0)), 2)
        print("two-round diagnostic and memory checks passed")
        return
    args.out.mkdir(parents=True, exist_ok=False)
    inputs = sources()
    for index, cpu in enumerate(CPU):
        window = sample(compiler, index, cpu, ROUNDS)
        require(sources() == inputs and digest(compiler) == PROGRAM, "inputs changed")
        window.update(program=PROGRAM, inputs=inputs, python=platform.python_version(),
                      system=platform.platform())
        with gzip.open(args.out / f"window{index + 1}.json.gz", "xt") as stream:
            json.dump(window, stream, separators=(",", ":"))
        print("window", index + 1, "complete", window["load"], flush=True)


if __name__ == "__main__":
    main()
