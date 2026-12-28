"""Each identity owns a fresh directory and its own uninterrupted V1 session."""
from contextlib import ExitStack
import ctypes
from time import clock_gettime_ns, perf_counter_ns as now

from ..stage74.report import require
from ..stage74edits import FORMAL, STEPS, fixture, inputs, sha, validate
from ..stage74edits.measure import finish, launch, memory
from ..stage79a import ORDERS
from .events import scheduling


def schedule(n=FORMAL):
    for label in "ABR":
        yield 0, "initial", "hot", label
    for i in range(n):
        for j, step in enumerate(("first", *STEPS)):
            modes = ["fresh", "hot"] if j else ["fresh"]
            if (i//2+j) % 2:
                modes.reverse()
            for mode in modes:
                for label in ORDERS[(i+j) % len(ORDERS)]:
                    yield i+1, step, mode, label


def cpuclock(proc):
    clock = ctypes.c_int()
    require(ctypes.CDLL(None).clock_getcpuclockid(proc.pid, ctypes.byref(clock)) == 0, "child clock")
    return clock_gettime_ns(clock.value)


def observe(exe, folder, session, step, edit, payload):
    if session:
        _, waited = scheduling(session)
        cpu_start = cpuclock(session)
    else:
        waited = cpu_start = 0
    start = now()
    if edit:
        path, content = edit
        (folder/path).write_bytes(content)
    saved = now()
    child = session or launch(exe, folder)
    try:
        child.stdin.write(payload)
        child.stdin.flush()
        raw = child.stdout.readline()
        read = now()
        validate(raw, step, "hot" if session else "fresh")
        checked = now()
        cpu_ns = cpuclock(child)-cpu_start
        core, wait = scheduling(child)
        rss, peak = memory(child)
        if not session:
            finish(child, step == "error")
        return dict(save_ns=saved-start if edit else 0, response_ns=read-start, checked_ns=checked-start,
                    cpu_ns=cpu_ns, cpu=core, wait_ns=wait-waited, rss=rss, peak=peak,
                    request=len(payload), reply=len(raw), checksum=sha(raw)), raw.decode()
    finally:
        if not session:
            if child.poll() is None:
                child.kill()
                child.wait()
            child.stdout.close()
            child.stderr.close()
            child.stdin.close()


def run(work, tools, rounds=FORMAL):
    files, edits, requests = fixture()
    rows, replies, sessions = [], {}, {}
    with ExitStack() as stack:
        for label in tools:
            for mode in ("hot", "fresh"):
                folder = work/label/mode
                folder.mkdir(parents=True)
                for name, data in files.items():
                    (folder/name).write_bytes(data)
        for i, step, mode, label in schedule(rounds):
            directory = work/label/mode
            exe = tools[label][0]
            if not i:
                sessions[label] = stack.enter_context(launch(exe, directory))
            session = sessions[label] if mode == "hot" else None
            row, reply = observe(exe, directory, session, step, edits.get(step), requests[step])
            require(replies.setdefault(row["checksum"], reply) == reply, "response collision")
            rows.append(dict(round=i, step=step, mode=mode, label=label, **row))
        for proc in sessions.values():
            finish(proc, True)
    return dict(inputs=inputs(), rows=rows, replies=replies)


def verify(record, cpu, rounds=FORMAL):
    require(record["inputs"] == inputs(), "changed edit inputs")
    requests = fixture()[2]
    seen, hot, fresh = set(), {}, {}
    for key, row in zip(schedule(rounds), record["rows"], strict=True):
        i, step, mode, label = key
        require((row["round"], row["step"], row["mode"], row["label"]) == key, "edit order")
        require(row["cpu"] == cpu and row["checked_ns"] >= row["response_ns"] > row["save_ns"] >= 0
                and row["peak"] >= row["rss"] > 0 and row["cpu_ns"] > 0 and row["wait_ns"] >= 0,
                "bad edit measurement")
        digest = row["checksum"]
        seen.add(digest)
        raw = record["replies"][digest].encode()
        require(sha(raw) == digest and len(raw) == row["reply"] and row["request"] == len(requests[step]),
                "different edit reply")
        reply = validate(raw, step, mode)
        for name in ("rebuilt", "reused", "plan_reused", "timing_rebound"):
            reply.pop(name, None)
        # Check every normalized answer, including cold validation and restoration.
        target = hot if mode == "hot" else fresh
        slot = "first" if step in ("initial", "repair") or step.endswith("_back") else step
        require(target.setdefault(slot, reply) == reply, f"changed {step} behavior")
    require(seen == set(record["replies"]) and hot == fresh, "different hot and fresh results")
