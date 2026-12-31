"""Collect independent LSP windows. --quick exercises behavior without timing or memory reads."""
import argparse
from contextlib import ExitStack
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
from select import select
import shutil
import signal
from tempfile import TemporaryDirectory
from time import perf_counter_ns, sleep, time_ns

from xumi_tools.coverage import require
from ..editor.test_server import LspClient
from ..stage86accept import HOLDOUT
from ..stage90reuse import CPU, INPUTS, LEAF, PROGRAM, ROUNDS, WORKSPACE, digest, tree, update
from ..stage90reuse.__main__ import Watch
from . import (BLOCKS, FAILURE, IDLE, MODES, STEPS, TEXT, fingerprint, notices, schedule)
from .replay import Project, switches


def resident(pid):
    proc = Path(f"/proc/{pid}")
    values = {line.split(":")[0]: int(line.split()[1]) for line in
              (proc / "smaps_rollup").read_text().splitlines()[1:] if ":" in line}
    # stat's second column can contain spaces.
    fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
    return dict(pid=pid, ticks=int(fields[11]) + int(fields[12]),
                fds=len(list((proc / "fd").iterdir())),
                **{k: values[k] for k in ("Rss", "Pss", "Private_Dirty", "Private_Clean", "Swap")})


class Client:
    def __init__(self, stack, compiler, mode, rounds, clock):
        self.clock = clock
        self.mode = mode
        self.client = c = LspClient()
        c.setUp()
        stack.callback(c.doCleanups)
        root = shutil.copytree(WORKSPACE, c.root, dirs_exist_ok=True)
        scratch = Path(stack.enter_context(TemporaryDirectory()))
        self.project = Project(compiler, root, scratch)
        self.requests = {step: self.project.request(step) for step in STEPS[1:]}
        self.binary = Path(shutil.copy2(compiler, scratch))
        require(digest(self.binary) == PROGRAM, "compiler copy")
        self.watch = Watch(stack, self.binary)
        c.start("--compiler-session", mode, "--project", root / "xdl.toml", compiler=self.binary)
        self.pid = c.proc.pid
        self.child = None
        self.events = []
        self.trace = sha256()
        self.failure = {} if mode == "process" else {"code": "E_EDITOR_CHECK"}
        self.changes = notices(root, rounds, self.failure)
        for _ in INPUTS:
            self.edit("open")

    def observe(self, step):
        pid = self.pid
        children = Path(f"/proc/{pid}/task/{pid}/children").read_text().split()
        if self.mode == "persistent" and step != "dead":
            child, = map(int, children)
            require(self.child in (None, child) and Path(f"/proc/{child}/exe").samefile(self.binary)
                    and os.sched_getaffinity(child) == os.sched_getaffinity(0), "wrong child")
            self.child = child
        else:
            require(not children, "unexpected child")
            self.child = None
        require(os.sched_getaffinity(pid) == os.sched_getaffinity(0), "LSP affinity")
        self.events.append([self.watch.drain(), self.child])

    def memory(self):
        result = [resident(self.pid)]
        if self.child:
            result.append(resident(self.child))
        return result

    def edit(self, name):
        c = self.client
        step, uri, version, replies = next(self.changes)
        require(name == step, "edit order")
        if name == "open":
            text = (c.root / INPUTS[len(self.events)]).read_text()
        else:
            text = TEXT["strict" if name == "dead" else name]
        actual, first, executed, result = [], None, None, None
        start = self.clock()
        if name == "open":
            c.open(uri, text)
        else:
            c.change(uri, version, dict(text=text))
        for path, rev, want in replies:
            items = c.diagnostics(path, rev)
            if name == "dead" and want:
                fault, = items
                require(fault["code"] == "E_EDITOR_CHECK" and fault["message"], "stale success")
                self.failure.update(fault)
            c.assertEqual(items, want)
            if items:
                first = self.clock() - start
            actual.append((path, rev, items))
        checked = self.clock() - start
        if name in self.requests:
            request = dict(self.requests[name], overlays={str(c.root / LEAF): text})
            reply = self.project.cold.run(c.root, request)
            result = self.project.verify(name, request, reply)
            executed = self.clock() - start
        update(self.trace, c.root, actual)
        self.observe(step)
        return [name, first, checked, executed, fingerprint(result) if result else None]

    def fault(self):
        first = self.edit("leaf_error")
        # Only this service's verified private executable is targeted.
        fd = os.pidfd_open(self.child)
        try:
            require(Path(f"/proc/{self.child}/exe").samefile(self.binary), "unexpected peer")
            signal.pidfd_send_signal(fd, signal.SIGKILL)
            require(select([fd], [], [], 5)[0], "compiler did not exit")
        finally:
            os.close(fd)
        return [first, *(self.edit(step) for step in FAILURE[1:])]

    def finish(self):
        require(next(self.changes, None) is None, "missing edit")
        self.client.shutdown()
        require(tree(self.client.root) == tree(WORKSPACE), "project changed")
        require(not self.child or not Path(f"/proc/{self.child}").exists(), "unreaped compiler")
        return dict(mode=self.mode, pid=self.pid, diagnostics=self.trace.hexdigest(),
                    events=self.events, shutdown=self.watch.drain(), failure=self.failure)


def window(compiler, index, quick=False):
    cpu = min(os.sched_getaffinity(0)) if quick else CPU[index]
    os.sched_setaffinity(0, {cpu})
    rounds = 2 if quick else ROUNDS * BLOCKS
    clock = (lambda: 0) if quick else perf_counter_ns
    start = time_ns()
    switch = switches(compiler)
    with ExitStack() as stack:
        keys = list(reversed(MODES)) if index else list(MODES)
        live = {k: Client(stack, compiler, MODES[k], rounds, clock) for k in keys}
        samples, memory = [], []
        load = [os.getloadavg()[0]]
        origin = clock()

        def snapshot(done, idle):
            if not quick:
                memory.append(dict(rounds=done, idle=idle, ns=clock() - origin,
                                   processes={k: s.memory() for k, s in live.items()}))

        snapshot(0, 0)
        block = ROUNDS * len(STEPS) * len(MODES)
        for i, (key, step) in enumerate(schedule(index, rounds), 1):
            samples.append([key, *live[key].edit(step)])
            if i % block == 0:
                snapshot(i // block * ROUNDS, 0)
        load.append(os.getloadavg()[0])
        if not quick:
            for seconds in IDLE:
                sleep(max(0, seconds - (clock() - origin - memory[BLOCKS]["ns"]) / 1e9))
                snapshot(rounds, seconds)
        wake = [[key, *live[key].edit(step)] for key, step in schedule(index, 1)]
        fault = live["P"].fault()
        sessions = {k: s.finish() for k, s in live.items()}
    return dict(cpu=cpu, start=start, end=time_ns(), load=load, hz=os.sysconf("SC_CLK_TCK"),
                switch=switch, samples=samples, memory=memory, wake=wake, fault=fault,
                sessions=sessions)


def identities():
    code = {p: tree(Path(p), "*.py") for p in (
        "xumi_tools/editor", "xumi_tools/project", "experiments/stage90resident",
        "experiments/stage90reuse", "experiments/stage86accept", "experiments/stage86projects",
        "experiments/editor", "experiments/stage90editor")}
    return dict(python=platform.python_version(), machine=platform.platform(), sources=code,
                capture=tree(WORKSPACE), serial=tree(HOLDOUT / "project"))


def main():
    from .review import check, functional
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--quick", action="store_true")
    group.add_argument("--out", type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    require(digest(compiler) == PROGRAM, "expected RC2 static compiler")
    if args.quick:
        functional(window(compiler, 0, True), 0, 2)
        print("two rounds, wake, crash/restart and V1 project switches passed")
        return
    args.out.mkdir(parents=True, exist_ok=False)
    inputs = identities()
    for index in range(len(CPU)):
        data = window(compiler, index)
        data.update(program=PROGRAM, inputs=inputs)
        path = args.out / f"window{index+1}.json.gz"
        path.write_bytes(gzip.compress(json.dumps(data, separators=(",", ":")).encode(), mtime=0))
        require(inputs == identities() and digest(compiler) == PROGRAM, "inputs changed")
        print(path, check(data, index)["load"], flush=True)


if __name__ == "__main__":
    main()
