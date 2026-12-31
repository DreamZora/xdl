"""Interleave independent RC2, same-file control and instrumented processes."""
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import signal
from tempfile import TemporaryDirectory
from time import monotonic_ns

from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..stage74edits.measure import finish, launch, memory, timeout
from ..stage86edits import RC2, SYSTEMS, Design, sha
from ..stage86edits.measure import compare, exchange, populate, save, sched
from . import LABELS, ordered
from .build import binary


def sample(folder, exe, design, step, hot, probe):
    cpu0, wait0 = sched(hot) if hot else (0, 0)
    payload = design.payloads[step]
    start = monotonic_ns()
    if step in design.edits:
        save(folder, design, step)
        saved = monotonic_ns()
    else:
        saved = start
    proc = hot or launch(exe, folder)
    spawned = monotonic_ns()
    try:
        raw = exchange(proc, payload)
        received = monotonic_ns()
        if probe:
            signal.alarm(15)
            try:
                trace = proc.stderr.readline()
                trace_received = monotonic_ns()
            finally:
                signal.alarm(0)
        design.validate(raw, step, "hot" if hot else "fresh")
        checked = monotonic_ns()
        cpu, wait = sched(proc)
        rss, peak = memory(proc)
        stats = dict(start_ns=start, save_ns=saved-start, spawn_ns=0 if hot else spawned-saved,
                     response_ns=received-start, checked_ns=checked-start, cpu_ns=cpu-cpu0,
                     wait_ns=wait-wait0, pid=proc.pid, rss_kib=rss, peak_kib=peak, response=sha(raw))
        if probe:
            stats.update(trace=json.loads(trace), trace_received_ns=trace_received)
        if hot is None:
            finish(proc, step == "error")
        return stats, raw.decode()
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    finally:
        if hot is None:
            proc.stdout.close()
            proc.stderr.close()


def collect(root, design, tools, rounds):
    rows, replies, folders, hot = [], {}, {}, {}
    root.mkdir()
    with ExitStack() as stack:
        for label in LABELS:
            for mode in ("hot", "fresh"):
                path = root / (label + mode)
                populate(path, design)
                folders[label, mode] = path
            hot[label] = stack.enter_context(launch(tools[label], folders[label, "hot"]))
        for i, step, mode, labels in ordered(rounds):
            for label in labels:
                stats, text = sample(folders[label, mode], tools[label], design, step,
                                     hot[label] if mode == "hot" else None, label == "probe")
                require(replies.setdefault(stats["response"], text) == text, "response hash collision")
                rows.append(dict(round=i, step=step, mode=mode, label=label, **stats))
            require(len({r["response"] for r in rows[-3:]}) == 1, "different reply bytes")
        for proc in hot.values():
            finish(proc, True)
    return dict(manifest=design.manifest(), replies=replies, rows=rows)


def measure(compiler, work, cpu, rounds):
    tools = dict(rc2=compiler, repeat=compiler, probe=binary(work))
    info = json.loads((work / "probe.json").read_text())
    ids = dict(rc2=RC2, repeat=RC2, probe=info["compiler"])

    def verify():
        require({k: digest(v) for k, v in tools.items()} == ids, "incorrect binary")
        require(all(digest(work / p) == h for p, h in info["patched"].items()), "changed probe source")

    verify()
    old = os.sched_getaffinity(0)
    require(cpu in old and "XDL_PHASES86" not in os.environ, "check CPU and unset XDL_PHASES86")
    previous = signal.signal(signal.SIGALRM, timeout)
    try:
        os.sched_setaffinity(0, {cpu})
        designs = {name: Design(name) for name in SYSTEMS}
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            outputs = {n: {label: compare(d, exe, base / (n+label)) for label, exe in tools.items()}
                       for n, d in designs.items()}
            os.environ["XDL_PHASES86"] = "1"
            model = next(s.partition(":")[2].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
                         if s.startswith("model name"))
            host = dict(cpu=cpu, model=model, kernel=platform.release(), python=platform.python_version(),
                        start=datetime.now(timezone.utc).isoformat(), load_start=os.getloadavg())
            systems = {n: dict(outputs=outputs[n], **collect(base / n, d, tools, rounds))
                       for n, d in designs.items()}
            host.update(end=datetime.now(timezone.utc).isoformat(), load_end=os.getloadavg())
    finally:
        os.environ.pop("XDL_PHASES86", None)
        signal.signal(signal.SIGALRM, previous)
        os.sched_setaffinity(0, old)
    verify()
    return dict(compilers=ids, probe=info, host=host, rounds=rounds, systems=systems)
