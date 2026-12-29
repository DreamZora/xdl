"""One pass over the existing four-format system deliveries, with independent peak readings."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic_ns

from ..stage72 import require
from ..stage74 import digest
from ..stage74systems import _materialize
from ..stage83legacy import read
from ..stage88release import flags, groups
from ..stage88release.prepare import stamp
from . import HERE

SYSTEMS = ("r6c", "n4b", "r8")
STEPS = groups("netmap")["delivery"]
REFERENCE = HERE.parent / "integration/delivery/production/controls.json.gz"


def run(folder, compiler, args):
    rss = folder / "rss"
    rss.unlink(missing_ok=True)
    start = monotonic_ns()
    result = subprocess.run(["/usr/bin/time", "-o", rss, "-f", "%M", compiler, *args],
                            capture_output=True, timeout=90, cwd=folder)
    elapsed = monotonic_ns() - start
    return dict(wall_ns=elapsed, peak_kib=int(rss.read_text()),
                reply=[result.returncode, result.stdout.decode(), result.stderr.decode()])


def deliver(compiler):
    reference = read(REFERENCE)["systems"]
    result = dict(compiler=digest(compiler), oracle=digest(REFERENCE), cpu=2, systems={})
    old = os.sched_getaffinity(0)
    try:
        os.sched_setaffinity(0, {2})
        for name in SYSTEMS:
            with TemporaryDirectory() as tmp:
                folder = Path(tmp)
                args, _ = _materialize(name, folder)
                require(args == reference[name]["args"], "different argument list")
                files = [*folder.glob("*.xdl"), *folder.glob("*.hex")]
                inputs = {p.name: stamp(p) for p in files}
                require(inputs == reference[name]["inputs"], "changed sources or firmware")
                commands = {}
                for step in STEPS:
                    suffix = flags("netmap", "verify") if step == "verify" else ["--emit", step, "-o", step]
                    commands[step] = run(folder, compiler, [*args, *suffix])
                require(inputs == {p.name: stamp(p) for p in files}, "input overwritten")
                result["systems"][name] = dict(inputs=inputs, commands=commands,
                                               outputs={k: stamp(folder / k) for k in STEPS[:-1]})
    finally:
        os.sched_setaffinity(0, old)
    verify(result, digest(compiler))
    return result


def verify(data, compiler):
    require(data["compiler"] == compiler and data["oracle"] == digest(REFERENCE) and data["cpu"] == 2
            and set(data["systems"]) == set(SYSTEMS), "delivery identity")
    original = read(REFERENCE)["systems"]
    summary = {}
    for name, result in data["systems"].items():
        expected = original[name]
        require(result["inputs"] == expected["inputs"] and set(result["commands"]) == set(STEPS)
                and result["outputs"] == {k: expected["files"][k] for k in STEPS[:-1]}, "delivery files")
        for key, row in result["commands"].items():
            reply = expected["replies"]["netmap"]["verify"] if key == "verify" else [0, "", ""]
            require(row["reply"] == reply and all(type(row[k]) is int and row[k] > 0
                    for k in ("wall_ns", "peak_kib")), "wrong output, clock or peak")
        summary[name] = dict(wall_ns=sum(r["wall_ns"] for r in result["commands"].values()),
                             peak_kib=max(r["peak_kib"] for r in result["commands"].values()))
    return summary
