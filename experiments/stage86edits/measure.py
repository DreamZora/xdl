"""Single-CPU V1 schedule and separate output differential checks."""
from datetime import datetime, timezone
import json
import os
import platform
from pathlib import Path
import signal
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..stage74edits.measure import finish, launch, memory, timeout
from . import OUTPUTS, RC2, STEPS, SYSTEMS, Design, schedule, sha, wire


def populate(path, design):
    path.mkdir()
    for name, content in design.files.items():
        (path/name).write_bytes(content)


def save(root, design, step):
    if step in design.edits:
        path, content = design.edits[step]
        (root/path).write_bytes(content)


def exchange(proc, payload):
    signal.alarm(15)
    try:
        proc.stdin.write(payload)
        proc.stdin.flush()
        return proc.stdout.readline()
    finally:
        signal.alarm(0)


def compare(design, binary, root):
    """Untimed second workload. Compare warm renders with new V1 and CLI at every step."""
    results = {}
    populate(root, design)
    with launch(binary, root) as hot:
        for step in ("initial", *STEPS):
            save(root, design, step)
            payload = wire(dict(json.loads(design.payloads[step]), emit=OUTPUTS))
            reply = design.validate(exchange(hot, payload), step, "hot", True)
            with launch(binary, root) as fresh:
                cold = design.validate(exchange(fresh, payload), step, "fresh", True)
                finish(fresh, step == "error")
            require(reply == cold, f"hot and fresh V1 disagree at {step}")
            if step == "error":
                results[step] = reply["diagnostic"]
                continue
            artifacts = reply["artifacts"]
            item = {}
            for target in OUTPUTS:
                args = design.args[:design.args.index("--image")] if target == "source-graph" else design.args
                cli = subprocess.run([binary, *args, "--emit", target], cwd=root,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
                require(cli.returncode == 0 and not cli.stderr, cli.stderr[:300])
                actual = cli.stdout.decode() if target in ("v", "sv") else json.loads(cli.stdout)
                require(actual == artifacts[target], f"CLI/V1 {target} at {step}")
                item[target] = sha(cli.stdout)
            results[step] = item
        finish(hot, True)
    return results


def sched(proc):
    return tuple(map(int, Path(f"/proc/{proc.pid}/schedstat").read_text().split()[:2]))


def sample(folder, binary, design, step, hot):
    cpu0, wait0 = sched(hot) if hot else (0, 0)
    payload = design.payloads[step]
    start = perf_counter_ns()
    save(folder, design, step)
    saved = perf_counter_ns()
    proc = hot or launch(binary, folder)
    spawned = perf_counter_ns()
    try:
        raw = exchange(proc, payload)
        received = perf_counter_ns()
        design.validate(raw, step, "hot" if hot else "fresh")
        verified = perf_counter_ns()
        cpu, wait = sched(proc)
        rss, peak = memory(proc)
        if hot is None:
            finish(proc, step == "error")
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    finally:
        if hot is None:
            proc.stdout.close()
            proc.stderr.close()
    return dict(save_ns=saved-start if step in design.edits else 0,
                spawn_ns=0 if hot else spawned-saved, response_ns=received-start,
                checked_ns=verified-start, cpu_ns=cpu-cpu0, wait_ns=wait-wait0,
                pid=proc.pid, rss_kib=rss, peak_kib=peak, response=sha(raw)), raw.decode()


def measure(binary, cpu, rounds):
    require(digest(binary) == RC2, "wrong compiler")
    old = os.sched_getaffinity(0)
    require(cpu in old, "CPU not allowed")
    previous = signal.signal(signal.SIGALRM, timeout)
    try:
        os.sched_setaffinity(0, {cpu})
        designs = {n: Design(n) for n in SYSTEMS}
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            outputs = {n: compare(d, binary, base/n) for n, d in designs.items()}
            model = next(s.partition(":")[2].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
                         if s.startswith("model name"))
            info = dict(cpu=cpu, model=model, kernel=platform.release(), python=platform.python_version(),
                        start=datetime.now(timezone.utc).isoformat(), load_start=os.getloadavg())
            systems = {}
            for name, design in designs.items():
                folders = {mode: base/(name+mode) for mode in ("fresh", "hot")}
                for path in folders.values():
                    populate(path, design)
                replies = {}
                rows = []
                with launch(binary, folders["hot"]) as session:
                    for i, step, mode in schedule(rounds):
                        stats, text = sample(folders[mode], binary, design, step,
                                             session if mode == "hot" else None)
                        replies[stats["response"]] = text
                        rows.append(dict(round=i, step=step, mode=mode, **stats))
                    finish(session, True)
                systems[name] = dict(outputs=outputs[name], manifest=design.manifest(),
                                     replies=replies, rows=rows)
            info.update(end=datetime.now(timezone.utc).isoformat(), load_end=os.getloadavg())
    finally:
        signal.signal(signal.SIGALRM, previous)
        os.sched_setaffinity(0, old)
    require(digest(binary) == RC2, "compiler changed")
    return dict(compiler=RC2, rounds=rounds, host=info, systems=systems)
