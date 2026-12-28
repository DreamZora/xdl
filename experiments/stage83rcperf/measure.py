"""Additional trials inside a fixed-core window. Never time a GNU time wrapper."""
import ctypes
from hashlib import sha256
import json
import subprocess
from tempfile import TemporaryDirectory
from pathlib import Path

from ..stage74 import digest, launch, stop
from ..stage74.report import require
from ..stage79a import ORDERS, PHASES
from ..stage79a.__main__ import measured
from ..stage79c.memory import inspect
from ..stage79events import edits, events
from ..stage82delivery import read
from ..stage82events.report import validate
from .manifest import ROOT


def triplets(fn):
    return [dict(order=order, values={k: fn(k) for k in order}) for order in ORDERS]


def session(work, exe, task, audit):
    child = launch(work, [exe, "--session-v1"])
    try:
        clock = ctypes.c_int()
        require(ctypes.CDLL(None).clock_getcpuclockid(child.pid, ctypes.byref(clock)) == 0, "child clock")
        events.channel(child, task["one"], False, clock.value)
        row = events.channel(child, task["full"], True, clock.value)
        return dict(**row, **audit(child.pid))
    finally:
        stop(child)


def probe(folder, exe, case, cpu, audit):
    usage, raw = measured(folder, [exe, "good"], audit=audit)
    usage["fork_rss"] = usage.pop("rss")
    row = dict(**usage, **json.loads(raw))
    validate(row, case, cpu)
    return row


def duplicate(data, bins, audit=None):
    prior = read(ROOT/"stage79c/samples.json.gz")
    records = {}
    for name, (folder, args, _) in data.items():
        meta = prior["cases"][name]
        *outputs, mapping = PHASES[name]
        flags = [*args, "--verify-map", mapping]
        for fmt in sorted(outputs):
            flags.extend(["--verify-"+fmt, fmt])
        path = folder/mapping
        saved = path.read_bytes()
        error = meta["controls"]["duplicate key"]
        try:
            path.write_bytes(saved[:-2]+b',"format":"unknown"}\n')
            stamp = digest(path)
            require(stamp == prior["runs"][name]["duplicate"]["input"], "different invalid input")
            if audit is None:
                values = {k: inspect(folder, [p, *flags], k, "duplicate", meta) for k, p in bins.items()}
            else:
                values = triplets(lambda k: measured(folder, [bins[k], *flags], audit=audit,
                                                     error_sha256=error)[0])
            require(stamp == digest(path), "changed invalid input")
            records[name] = dict(input=stamp, error=error, values=values)
        finally:
            path.write_bytes(saved)
    return records


def peak(work, exe, task):
    args = ["/usr/bin/time", "-o", "session.peak", "-f", "%M", exe, "--session-v1"]
    target = work/"session.peak"
    target.unlink(missing_ok=True)
    request = task["one"][0]+task["full"][0]
    result = subprocess.run(args, cwd=work, input=request, capture_output=True, timeout=60, check=True)
    replies = result.stdout.splitlines(keepends=True)
    require(len(replies) == 2 and not result.stderr, "wrong session response count")
    for reply, name in zip(replies, ("one", "full"), strict=True):
        header, sep, trace = reply.partition(b',"trace":')
        require(sep and trace == task[name][1] and json.loads(header+b"}")["plan_reused"] is (name == "full"),
                "wrong peak session response")
    return dict(peak=int(target.read_text()), checksum=sha256(replies[1]).hexdigest())


def interactive(work, data, cases, task, bins, probes, cpu, audit):
    errors = duplicate(data, bins, audit)
    kernel = {name: triplets(lambda k: probe(work/name, probes[k], case, cpu, audit))
              for name, case in cases.items()}
    requests = triplets(lambda k: session(work, bins[k], task, audit))
    with TemporaryDirectory() as tmp:
        editor = edits.run(Path(tmp), {k: [exe] for k, exe in bins.items()})
    return dict(duplicate=errors, kernel=kernel, session=requests, editor=editor)
