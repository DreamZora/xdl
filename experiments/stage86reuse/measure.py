"""Interleave uninstrumented static binaries with one process per label."""
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import signal
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..stage74edits.measure import finish, launch, timeout
from ..stage82cores import private_group
from ..stage86edits import RC2, SYSTEMS, Design
from ..stage86edits.measure import compare, populate
from ..stage86phases.build import binary
from ..stage86phases.measure import sample
from . import CHANGES, LABELS, PATCH, schedule


def collect(folder, design, tools, cpu, guard):
    rows, replies, hot = [], {}, {}
    folder.mkdir()
    outputs = {k: compare(design, exe, folder / ("check" + k)) for k, exe in tools.items()}
    with ExitStack() as stack:
        for key in LABELS:
            populate(folder/key, design)
            hot[key] = stack.enter_context(launch(tools[key], folder/key))
        grouping = {k: guard(proc.pid) for k, proc in hot.items()}
        for i, step, labels in schedule(cpu):
            for k in labels:
                stats, text = sample(folder/k, tools[k], design, step, hot[k], False)
                require(replies.setdefault(stats["response"], text) == text, "response collision")
                rows.append(dict(round=i, step=step, label=k, **stats))
            require(len({r["response"] for r in rows[-3:]}) == 1, "unequal replies")
        for proc in hot.values():
            guard(proc.pid)
            finish(proc, True)
    return dict(grouping=grouping, manifest=design.manifest(), outputs=outputs, replies=replies, rows=rows)


def measure(compiler, work, cpu, patch=PATCH, *, changes=CHANGES):
    tools = dict(A=compiler, R=compiler, B=binary(work))
    info = json.loads(patch.with_name("build.json").read_bytes())
    ids = dict(A=RC2, R=RC2, B=info["compiler"])

    def verify():
        require({k: digest(v) for k, v in tools.items()} == ids, "wrong program")
        require(digest(patch) == info["patch"] and
                {p: digest(work/p) for p in changes} == info["changed"], "wrong sources")

    return measure_programs(tools, ids, info, cpu, verify)


def measure_programs(tools, ids, info, cpu, verify):
    """Apply the same schedule to either a frozen patch or a pair of real revisions."""
    verify()
    old = os.sched_getaffinity(0)
    previous = signal.signal(signal.SIGALRM, timeout)
    try:
        require(cpu in old, "CPU unavailable")
        os.sched_setaffinity(0, {cpu})
        guard = private_group()
        with TemporaryDirectory() as tmp:
            model = next(s.partition(":")[2].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
                         if s.startswith("model name"))
            host = dict(cpu=cpu, model=model, kernel=platform.release(), python=platform.python_version(),
                        start=datetime.now(timezone.utc).isoformat(), load_start=os.getloadavg())
            systems = {n: collect(Path(tmp)/n, Design(n), tools, cpu, guard) for n in SYSTEMS}
            host.update(end=datetime.now(timezone.utc).isoformat(), load_end=os.getloadavg())
    finally:
        signal.signal(signal.SIGALRM, previous)
        os.sched_setaffinity(0, old)
    verify()
    return dict(programs=ids, build=info, host=host, systems=systems)
