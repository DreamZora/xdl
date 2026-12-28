"""Rerun the full independent suites. Compare every field except the executable digests."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import redirect_stdout
import io
import json
import re
import subprocess
import sys

from ..rtl_map.audit import require
from ..stage7d.measure import digest
from ..stage17.compatibility import fft_cost
from . import HERE, ROOT, SUITES, fingerprint

ALL = (*SUITES, "round3.batches", "narrow_fix")


def archive(suite):
    path = ("narrow_fix/current13.json" if suite == "stage13"
            else suite.replace(".", "/") + "/results.json")
    return HERE.parent / path


def verify(suite, report, binaries):
    expected = json.loads(archive(suite).read_bytes())
    metadata = ("binaries" if suite == "round3.batches" else
                None if "compiler" in expected else "tools")
    fields = (("interpreter", "orc") if metadata == "binaries" else
              ("xdl",) if suite == "stage46e" else
              ("xdl", "orc") if suite == "stage46i" else
              ("compiler",) if suite == "stage62flow" else ("compiler", "orc"))
    provenance = expected[metadata] if metadata else expected
    for key in fields:
        require(len(provenance[key]) == 64, f"{suite} missing known provenance")
        provenance[key] = binaries["orc" if key == "orc" else "compiler"]
    require(fingerprint(expected) == fingerprint(report), f"changed {suite} report")
    groups = report["runs" if "runs" in report else "versions" if "versions" in report else "cases"]
    return dict(reference=digest(archive(suite)), rows=len(groups))


def replay(suite, out, programs, stamps, jobs):
    cmd = [sys.executable, "-m", "experiments." + suite, "--compiler", programs["compiler"]]
    if suite == "stage62flow":
        result = out / suite / "results.json"
        cmd += ["--out", result.parent]
    else:
        result = out / (suite + ".json")
        cmd += ["--json", result]
        if suite != "stage46e":
            cmd += ["--orc", programs["orc"]]
        if suite not in ("stage13", "stage22", "stage46c", "narrow_fix"):
            cmd += ["--jobs", str(jobs if suite == "stage46h" else min(jobs, 2))]
    log = out / (suite + ".log")
    with log.open("x") as output:
        proc = subprocess.run(cmd, stdout=output, stderr=subprocess.STDOUT, cwd=ROOT, timeout=2400)
    require(not proc.returncode, f"{suite} failed, see {log}")
    summary = verify(suite, json.loads(result.read_bytes()), stamps)
    print(suite, summary["rows"], "rows match", flush=True)
    return summary


def fft(compiler, out):
    counts = {}
    for name in ("historical", "current"):
        stream = io.StringIO()
        with redirect_stdout(stream):
            fft_cost(compiler, historical=name == "historical")
        lines = stream.getvalue()
        (out / f"fft-{name}.log").write_text(lines)
        counts[name] = [int(n) for n in re.findall(r"XNarrow (?:False|True) (\d+) Counter", lines)]
        require(len(counts[name]) == 4, name)
    require(counts == dict(historical=[1816, 1816, 1864, 1864], current=[1816]*4), "FFT cost drift")
    return counts


def all_suites(out, programs, stamps, jobs):
    # Start wide products first. Other independent suites use their own local pools.
    with ThreadPoolExecutor(min(jobs, 4)) as pool:
        futures = {pool.submit(replay, suite, out, programs, stamps, jobs): suite
                   for suite in sorted(ALL, key=lambda name: name != "stage46h")}
        return {futures[f]: f.result() for f in as_completed(futures)}
