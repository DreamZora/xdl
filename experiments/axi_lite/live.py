"""Use observed handshakes to generate the next target inputs."""
import json
from pathlib import Path
import signal
import subprocess

from ..rv32.core.live import observe
from ..stage6a.oracle import _check
from . import bridge, cpu, protocol


def _finish(process, engine, samples):
    process.stdin.close()
    _check(process.stdout.readline(), dict(samples=samples, checked=0, status="ok", engine=engine),
           "interactive completion")
    if process.wait() or process.stdout.read(1) or process.stderr.read(1):
        raise ValueError(f"{engine}: nonzero exit or extra simulator output")


def paired(process, engine):
    """A registered receiver waits until both AW and W are offered."""
    idle = dict.fromkeys(bridge.INPUTS, 0) | {"rsp_ready": 1}
    rows = []
    allow = respond = 0
    accepted = delivered = None
    for n in range(1, 9):
        pins = dict(idle, rst=int(n == 1), awready=allow, wready=allow, bvalid=respond)
        if n == 2:
            pins.update(req_valid=1, write_en=1, addr=0x1000, size_code=2,
                        strb=15, req_data=0xDEADBEEF)
        process.stdin.write(json.dumps(dict(inputs=pins)) + "\n")
        process.stdin.flush()
        record = json.loads(process.stdout.readline())
        pre = record["before"]
        rows.append((pins, record["after"], pre))
        if pins["rst"]:
            continue
        if n == 2 and not pre["req_ready"]:
            raise ValueError("bridge failed to accept the local write")
        if allow:
            if not (pre["awvalid"] and pre["wvalid"] and pre["awaddr"] == 0x1000
                    and pre["wdata"] == 0xDEADBEEF and pre["wstrb"] == 15):
                raise ValueError(f"sample {n}: lost paired offer")
            accepted = n
            allow, respond = 0, 1
        elif respond and pre["bready"]:
            if not pre["rsp_valid"] or pre["rsp_error"]:
                raise ValueError(f"sample {n}: local write response lost")
            delivered = n
            respond = 0
        elif not respond:
            allow = pre["awvalid"] & pre["wvalid"]
    _finish(process, engine, len(rows))
    if accepted is None:
        raise ValueError("sample 8: no paired AW/W transfer while target waits for both VALID")
    if (accepted, delivered) != (4, 5):
        raise ValueError(f"wrong paired transfer edges {accepted}, {delivered}")
    bus = protocol.check(rows, single=True)
    if bus["handshakes"] != dict(aw=1, w=1, b=1, ar=0, r=0):
        raise ValueError("unexpected additional transfers")
    return dict(accepted=accepted, delivered=delivered, samples=len(rows))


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

    _finish(process, engine, len(rows))
    cases = cpu.audit(rows)
    bus = protocol.check(rows, single=True)
    return dict(engine=engine, samples=len(rows), programs=len(cases),
                commits=sum(c["commits"] for c in cases.values()),
                transactions=sum(c["transactions"] for c in cases.values()),
                clears=sum(c["clears"] for c in cases.values()), handshakes=bus["handshakes"])


def replay(work: Path, command: list, engine: str, exchange=_exchange) -> dict:
    """Each input must produce a full result before the next edge can be sent."""
    def expired(*_):
        raise TimeoutError(f"{command[1]} {engine}: incomplete simulation after 30 seconds")

    with subprocess.Popen([*command, "--engine", engine, "--sim", "-"], cwd=work,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True) as process:
        previous = signal.signal(signal.SIGALRM, expired)
        signal.setitimer(signal.ITIMER_REAL, 30)
        try:
            return exchange(process, engine)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)
            if process.poll() is None:
                process.kill()
