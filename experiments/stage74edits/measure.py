"""Linux subprocess measurement with one in-flight V1 request and explicit process lifetime."""
from contextlib import ExitStack
from datetime import datetime, timezone
import os
from pathlib import Path
import signal
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..stage54perf.__main__ import host
from . import VERSIONS, fixture, inputs, schedule, sha, validate


def memory(proc):
    lines = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
    data = {line.partition(":")[0]: int(line.split()[1]) for line in lines
            if line.startswith(("VmHWM:", "VmRSS:")) and line.endswith(" kB")}
    return data["VmRSS"], data["VmHWM"]


def launch(binary, work):
    return subprocess.Popen([binary, "--session-v1"], cwd=work, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def finish(proc, errors):
    proc.stdin.close()
    require(proc.wait(timeout=10) == int(errors) and not proc.stdout.read()
            and not proc.stderr.read(), "unexpected session status or output")


def timeout(signum, frame):
    raise TimeoutError("V1 did not reply within 15 seconds")


def sample(binary, folder, session, step, edit, payload):
    start = perf_counter_ns()
    if edit:
        path, content = edit
        (folder/path).write_bytes(content)
    saved = perf_counter_ns()
    proc = session or launch(binary, folder)
    try:
        signal.alarm(15)
        proc.stdin.write(payload)
        proc.stdin.flush()
        raw = proc.stdout.readline()
        read = perf_counter_ns()
        validate(raw, step, "hot" if session else "fresh")
        checked = perf_counter_ns()
        signal.alarm(0)
        rss, hwm = memory(proc)
        if session is None:
            finish(proc, step == "error")
        return dict(save_ns=saved-start if edit else 0, response_ns=read-start,
                    checked_ns=checked-start, request_bytes=len(payload), response_bytes=len(raw),
                    rss_kib=rss, peak_kib=hwm, response=sha(raw)), raw.decode()
    except BaseException:
        signal.alarm(0)
        proc.kill()
        proc.wait()
        raise
    finally:
        if session is None:
            proc.stdout.close()
            proc.stderr.close()


def run(binaries, rounds, cpu, root):
    """Caller supplies a single logical CPU and an empty destination for all evidence."""
    saved_affinity = os.sched_getaffinity(0)
    require(cpu in saved_affinity, f"CPU {cpu} is outside the available affinity set")
    info = host(cpu)
    snapshots = {k: digest(p) for k, p in binaries.items()}
    files, edits, requests = fixture()
    folders, sessions, replies, rows = {}, {}, {}, []
    previous = signal.signal(signal.SIGALRM, timeout)
    try:
        os.sched_setaffinity(0, {cpu})
        with TemporaryDirectory(dir=root) as tmp, ExitStack() as stack:
            for version in VERSIONS:
                for mode in ("fresh", "hot"):
                    folder = Path(tmp)/version/mode
                    folder.mkdir(parents=True)
                    folders[version, mode] = folder
                    for path, value in files.items():
                        (folder/path).write_bytes(value)
            for i, step, version, mode in schedule(rounds):
                folder = folders[version, mode]
                if step == "initial":
                    sessions[version] = stack.enter_context(launch(binaries[version], folder))
                session = sessions[version] if mode == "hot" else None
                metrics, raw = sample(binaries[version], folder, session, step, edits.get(step), requests[step])
                require(replies.setdefault(metrics["response"], raw) == raw, "response digest collision")
                rows.append(dict(round=i, step=step, version=version, mode=mode, **metrics))
            for proc in sessions.values():
                finish(proc, True)
    finally:
        signal.signal(signal.SIGALRM, previous)
        os.sched_setaffinity(0, saved_affinity)
    require(snapshots == {k: digest(p) for k, p in binaries.items()}, "compiler changed")
    info.update(end=datetime.now(timezone.utc).isoformat(), load_end=os.getloadavg())
    return dict(format="xdl-v1-edits-1", rounds=rounds, host=info, compilers=snapshots,
                inputs=inputs(), replies=replies, rows=rows)
