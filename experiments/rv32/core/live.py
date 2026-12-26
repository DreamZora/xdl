"""Run the candidate as a bus master. Only send inputs, never expected outputs."""

import json
from pathlib import Path
import signal
import subprocess

from ...stage6a.oracle import _check, _unique_object
from ..contract import BASE, Commit, compare
from .oracle import Memory, RESET


def commit(order, pins):
    write = (pins["rd"], pins["rd_data"]) if pins["rd_we"] else None
    memory = None
    if pins["rmask"] or pins["wmask"]:
        memory = ("R" if pins["rmask"] else "W", pins["mem_addr"],
                  pins["rmask"] | pins["wmask"], pins["mem_data"])
    return Commit(order, pins["pc"], pins["insn"], pins["next_pc"], write, memory)


def observe(line, sample, before, after, label, locations=None):
    record = json.loads(line, object_pairs_hook=_unique_object)
    for phase, expected in (("before", before), ("after", after)):
        actual = record[phase]
        if expected is None or actual is None:
            continue
        for pin, value in expected.items():
            if actual.get(pin) != value:
                source = (locations or {}).get(pin, "Core32")
                raise ValueError(f"{source}: {label}: sample {sample} {phase} {pin} "
                                 f"expected={value} actual={actual.get(pin)}")
    _check(line, dict(sample=sample, before=before, after=after), label)
    return record


def exchange(process, plans, engine, locations):
    previous = None
    sample = 0
    for case, rows, summary in plans:
        memory = Memory(case)
        commits = []
        for index, (inputs, after, before) in enumerate(rows):
            sample += 1
            # Core outputs depend only on state. Feed the actual previous
            # post-edge request back into RAM before advancing this edge.
            stimulus = RESET if index == 0 else memory.step(previous, reset=bool(inputs["rst"]))
            if stimulus != inputs:
                raise ValueError(f"{case.name} sample {sample}: wrong handshake {stimulus}")
            process.stdin.write(json.dumps(dict(inputs=stimulus)) + "\n")
            process.stdin.flush()
            line = process.stdout.readline()
            if not line:
                raise ValueError(f"{engine} stopped at {case.name} sample {sample}")
            order = len(commits)
            pc = case.commits[order-1].next_pc if order else BASE
            label = f"{engine} {case.name} commit {order} pc={pc:#x}"
            record = observe(line, sample, before or None, after, label, locations)
            old = record["before"]
            if not stimulus["rst"] and old["retire"]:
                commits.append(commit(order, old))
            previous = record["after"]
        compare(case.commits, commits)
        if memory.finish() != summary:
            raise ValueError(f"{case.name}: incorrect bus history")
    process.stdin.close()
    _check(process.stdout.readline(), dict(samples=sample, checked=0, status="ok", engine=engine),
           "completion")
    if process.wait() or process.stdout.read(1) or process.stderr.read(1):
        raise ValueError(f"{engine}: nonzero status or trailing output")
    return sample


def replay(work: Path, command, plans, engine):
    def expired(*_):
        raise TimeoutError(f"{engine}: incomplete simulation after 30 seconds")

    with subprocess.Popen([*command, "--sim", "-"], cwd=work, text=True, env={"PATH": ""},
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE) as process:
        previous = signal.signal(signal.SIGALRM, expired)
        signal.setitimer(signal.ITIMER_REAL, 30)
        try:
            lines = (work / "Core32.xdl").read_text().splitlines()
            locations = {line.split()[1]: f"Core32.xdl:{i} in Core32"
                         for i, line in enumerate(lines, 1) if line.strip().startswith("drive ")}
            return exchange(process, plans, engine, locations)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)
            if process.poll() is None:
                process.kill()
