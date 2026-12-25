"""Check all frozen traces, last-row failures and repairs in a single V1 process."""

import argparse
import json
from pathlib import Path
import signal
import subprocess
from tempfile import TemporaryDirectory

from ..orc.measure import encoded
from ..stage6a.oracle import _unique_object
from .cases import SUITES, prepare, workloads
from .check_bundles import replay
from .edits import finish
from .long_session import encode
from .measure import compare, digest


def request(session, message):
    # A full FIFO trace plus its captured input is much larger than the 1 MiB
    # build-session limit. Bound the read and wait for a complete line before editing.
    def expired(*_):
        raise TimeoutError(f"no V1 response for {message['top']}")

    previous = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, 30)
    try:
        session.stdin.write(encoded(message))
        session.stdin.flush()
        line = session.stdout.readline(64 * 1024 * 1024)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    if not line.endswith(b"\n"):
        raise ValueError(f"{message['top']}: incomplete or oversized reply")
    reply = json.loads(line, object_pairs_hook=_unique_object)
    if encode(reply["version"]) != "1":
        raise ValueError("wrong session version")
    return reply


def check_trace(reply, expected):
    # Canonical JSON distinguishes false from zero and floats from integers.
    if not isinstance(reply["trace"], list):
        raise ValueError("expected a trace array")
    compare(b"".join(encoded(record) for record in reply["trace"]), expected)


def success(session, case, message, expected, reused):
    reply = request(session, message)
    if (reply["ok"] is not True or reply["top"] != case.top or reply["artifacts"] != {}
            or reply["plan_reused"] is not reused or (reused and reply["rebuilt"] != [])
            or "diagnostic" in reply or "bundle" in reply):
        raise ValueError(f"{case.name}: incorrect build or reuse after edit: {reply.get('diagnostic')}")
    check_trace(reply, expected)


def check_case(binary, session, case, work, empty):
    count, expected, _, fingerprint = prepare(case, work)
    # prepare() models the unchecked CLI. Here every row includes an expectation.
    observations, _, _ = expected.rstrip(b"\n").rpartition(b"\n")
    summary = dict(engine="interpreter", status="ok", samples=count, checked=count)
    expected = observations + b"\n" + encoded(summary)
    # Relative paths ensure no input can be resolved from the empty replay directory.
    files = [p.relative_to(Path.cwd()) for p in case.sources]
    for path in files:
        (work / path).parent.mkdir(parents=True, exist_ok=True)
        (work / path).write_bytes(path.read_bytes())
    stimulus = work / "checked.jsonl"
    message = dict(version=1, top=str(files[0]), libs=list(map(str, files[1:])),
                   params=case.params, sim=stimulus.name)
    success(session, case, message, expected, False)

    original = stimulus.read_bytes()
    prefix, _, last = original.rstrip(b"\n").rpartition(b"\n")
    row = json.loads(last)
    pin = next(iter(case.outputs))
    actual = row["expect"][pin]
    row["expect"][pin] ^= 1
    stimulus.write_bytes(prefix + b"\n" + encoded(row))
    event = dict(kind="sample", index=count, phase="after", signal=pin, inputs=row["inputs"],
                 expected=actual ^ 1, actual=actual)
    reply = request(session, message | dict(capture=True))
    diagnostic = reply["diagnostic"]
    if (set(reply) != {"version", "ok", "diagnostic", "trace", "bundle"}
            or reply["ok"] is not False or diagnostic["code"] != "E_MISMATCH"
            or encode(diagnostic["event"]) != encode(event)
            or diagnostic["secondary"]["file"] != stimulus.name
            or encode(diagnostic["secondary"]["line"]) != str(count)):
        raise ValueError(f"{case.name}: wrong last-row diagnostic: {diagnostic}")
    check_trace(reply, observations.rpartition(b"\n")[0] + b"\n")
    bundle = work / "failure.json"
    bundle.write_text(encode(reply["bundle"]))
    replay(binary, bundle, empty, diagnostic)
    if any(empty.iterdir()):
        raise ValueError("unexpected files after replay")

    stimulus.write_bytes(original)
    success(session, case, message, expected, True)
    print(f"{case.name} {count} samples, {fingerprint[:12]}, last-row failure and repair passed")
    return count


def verify(binary):
    original = digest(binary)
    total = 0
    with TemporaryDirectory() as tmp:
        work, empty = Path(tmp) / "project", Path(tmp) / "empty"
        work.mkdir()
        empty.mkdir()
        with subprocess.Popen([binary, "--session-v1"], cwd=work, env={}, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as session:
            try:
                for suite, frozen in SUITES.items():
                    cases = workloads(suite)
                    if [case.name for case in cases] != list(frozen):
                        raise ValueError(f"incomplete or reordered suite: {suite}")
                    for case in cases:
                        total += check_case(binary, session, case, work, empty)
                finish(session, 1)
            finally:
                if session.poll() is None:
                    session.kill()
    if digest(binary) != original:
        raise ValueError("compiler changed during verification")
    print(f"{total} samples per sweep, compiler sha256 {original}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", required=True, type=Path)
    verify(cli.parse_args().compiler.resolve(strict=True))
