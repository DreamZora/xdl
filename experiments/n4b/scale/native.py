"""Resource-bounded Xumi commands and independent signed-off samples."""
from hashlib import sha256
import json
import resource
import subprocess
from time import perf_counter_ns

from . import stimulus, vectors

MEMORY = 3 << 30


def budget():
    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    resource.setrlimit(resource.RLIMIT_AS, (min(MEMORY, soft) if soft > 0 else MEMORY, hard))


def run(work, args, failure=None):
    cmd = ["/usr/bin/time", "-q", "-o", "rss", "-f", "%M", *args]
    begin = perf_counter_ns()
    p = subprocess.run(cmd, capture_output=True, cwd=work, timeout=180)
    cost = dict(ns=perf_counter_ns()-begin, peak_kib=int((work/"rss").read_text()))
    if failure:
        err = p.stderr.decode()
        if p.returncode != 1 or p.stdout or failure not in err:
            raise ValueError(f"expected {failure}, got {p.returncode}, {err[:200]}")
        return None, cost | dict(diagnostic=err.strip())
    if p.returncode or p.stderr:
        raise ValueError(f"unexpected {p.returncode}: {p.stderr[:300]}")
    return p.stdout, cost | dict(bytes=len(p.stdout), sha256=sha256(p.stdout).hexdigest())


def check(raw, n, limit, origin=1):
    lines = iter(raw.splitlines())
    for i, vector in enumerate(vectors(n, limit, origin), 1):
        want = dict(sample=i, before=vector.get("before"), after=vector["expect"])
        if json.loads(next(lines)) != want:
            raise ValueError(f"wrong observation at {i}")
    if json.loads(next(lines)) != dict(engine="interpreter", samples=i, checked=i, status="ok"):
        raise ValueError("wrong trace footer")
    if next(lines, None) is not None:
        raise ValueError("unexpected trace suffix")


def simulate(work, cmd, n, limit=None, *, refuse=False):
    evidence = stimulus(work, n, limit)
    data, costs = run(work, [*cmd, "--sim", "vectors.jsonl"], "E_TARGET" if refuse else None)
    if data:
        check(data, n, limit)
    return costs | dict(input=evidence, full=not limit, status="guard" if refuse else "pass")
