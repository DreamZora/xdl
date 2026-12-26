"""Run CoreAxi with RAM and MMIO responses derived from actual AXI handshakes."""
import json
from pathlib import Path
import signal
import subprocess

from ..rv32.core.live import observe
from ..stage6a.oracle import _check
from . import cpu, protocol


def _exchange(process, engine):
    rows = []
    locations = {pin: f"CoreAxi.{pin}" for pin in cpu.OUTPUTS}
    for program, start, plan, _ in cpu._plans():
        memory = cpu.Memory(program)
        label = f"{engine} {program.name}"
        for n, (expected, after, before) in enumerate(plan, start):
            # The schedule determines only reset, address/data backpressure
            # and when the target can reply. The observed request determines
            # the channel, status and data, including the pre-clear snapshot.
            stimulus = cpu.QUIET.copy()
            for pin in ("rst", "arready", "awready", "wready"):
                stimulus[pin] = expected[pin]
            if expected["rvalid"] or expected["bvalid"]:
                if memory.reply is None:
                    raise ValueError(f"{label} sample {n}: no accepted request to answer")
                channel, code, data = memory.reply
                stimulus[channel+"valid"] = 1
                stimulus[channel+"resp"] = code
                stimulus["rdata"] = data
            if stimulus != expected:
                raise ValueError(f"{label} sample {n}: expected {expected}, got {stimulus}")
            process.stdin.write(json.dumps(dict(inputs=stimulus)) + "\n")
            process.stdin.flush()
            line = process.stdout.readline()
            if not line:
                raise ValueError(f"{label} sample {n}: simulator stopped early")
            record = observe(line, n, before if n > 1 else None, after, label, locations)
            if not stimulus["rst"]:
                memory.step(n, stimulus | record["before"])
            rows.append((stimulus, record["after"], record["before"]))

    process.stdin.close()
    _check(process.stdout.readline(), dict(samples=len(rows), checked=0, status="ok", engine=engine),
           "CoreAxi completion")
    if process.wait() or process.stdout.read(1) or process.stderr.read(1):
        raise ValueError(f"{engine}: nonzero exit or extra simulator output")
    cases = cpu.audit(rows)
    bus = protocol.check(rows, single=True)
    return dict(engine=engine, samples=len(rows), programs=len(cases),
                commits=sum(c["commits"] for c in cases.values()),
                transactions=sum(c["transactions"] for c in cases.values()),
                clears=sum(c["clears"] for c in cases.values()), handshakes=bus["handshakes"])


def replay(work: Path, command: list, engine: str) -> dict:
    """Each input must produce a full result before the next edge can be sent."""
    def expired(*_):
        raise TimeoutError(f"CoreAxi {engine}: incomplete simulation after 30 seconds")

    with subprocess.Popen([*command, "--engine", engine, "--sim", "-"], cwd=work,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True) as process:
        previous = signal.signal(signal.SIGALRM, expired)
        signal.setitimer(signal.ITIMER_REAL, 30)
        try:
            return _exchange(process, engine)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)
            if process.poll() is None:
                process.kill()
