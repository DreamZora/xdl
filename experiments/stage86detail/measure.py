"""Run the resident columns of 86b with the same unmeasured cold comparisons."""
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
from ..stage86edits import RC2, SYSTEMS, Design
from ..stage86edits.measure import compare, populate
from ..stage86phases import LABELS, ordered
from ..stage86phases.build import binary
from ..stage86phases.measure import sample
from . import HERE


def collect(root, design, tools, rounds):
    rows, replies, processes = [], {}, {}
    root.mkdir()
    with ExitStack() as stack:
        for label in LABELS:
            populate(root / label, design)
            processes[label] = stack.enter_context(launch(tools[label], root / label))
        for i, step, mode, labels in ordered(rounds):
            if mode != "hot":
                continue
            for label in labels:
                stats, text = sample(root / label, tools[label], design, step,
                                     processes[label], label == "probe")
                require(replies.setdefault(stats["response"], text) == text, "response hash collision")
                rows.append(dict(round=i, step=step, label=label, **stats))
            require(len({r["response"] for r in rows[-len(labels):]}) == 1, "different reply bytes")
        for proc in processes.values():
            finish(proc, True)
    return dict(manifest=design.manifest(), replies=replies, rows=rows)


def measure(compiler, work, cpu, rounds):
    tools = dict(rc2=compiler, repeat=compiler, probe=binary(work))
    info = json.loads((work / "probe.json").read_text())
    ids = dict(rc2=RC2, repeat=RC2, probe=info["compiler"])

    def verify():
        require(info == json.loads((HERE / "probe.json").read_text()), "different probe")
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
            outputs = {name: {k: compare(d, exe, base / (name+k)) for k, exe in tools.items()}
                       for name, d in designs.items()}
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
