"""Pair unchanged checks and edits in one V1 session with fresh V1 processes."""
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns

from ...interconnect.edits import normalized
from ...stage7d.check_session import request
from ...stage7d.edits import finish, launch
from ...stage7d.long_session import apply, encode, memory
from ..project import materialize
from . import check_tile, steps, stimulus


def fingerprint(text):
    return sha256(text.encode()).hexdigest()


@contextmanager
def session(work, compiler, errors=False):
    with launch(work, [compiler, "--session-v1"]) as proc:
        try:
            yield proc
            finish(proc, int(errors))
        finally:
            if proc.poll() is None:
                proc.kill()


def diagnostic(reply, expected, sources):
    code, file, word = expected
    d = reply["diagnostic"]
    primary = d["primary"]
    snippet = sources[file].splitlines()[primary["line"]-1]
    instance = "Conv.back.convert" if code == "E_RANGE" else "Conv.queue"
    if (reply["ok"] is not False or d["code"] != code or d["instance"] != instance
            or primary["file"] != file or "trace" in reply or "artifacts" in reply
            or snippet[primary["column"]-1:primary["end_column"]-1] != word):
        raise ValueError(f"unexpected diagnostic: {d}")
    return dict(code=code, instance=instance, primary=primary)


def check(reply, label, expected, files, verify=check_tile, cold=False):
    if isinstance(expected, tuple):
        return diagnostic(reply, expected, files)
    names = {Path(path).stem for path in files}
    rebuilt = names if cold else expected
    if (reply["ok"] is not True or reply["top"] != "Conv"
            or sorted(reply["rebuilt"]) != sorted(rebuilt)
            or sorted(reply["reused"]) != sorted(names - rebuilt)
            or reply["timing_rebound"] is not bool(rebuilt)
            or reply["plan_reused"] is not (not rebuilt)
            or set(reply["artifacts"]) != {"v", "sv"}):
        raise ValueError(f"{label}: incorrect definition or plan reuse")
    tile = verify(reply["trace"], label in ("bias", "fix_bias"))
    return dict(rebuilt=sorted(rebuilt), plan_reused=not rebuilt,
                tile_sha256=fingerprint(encode(tile)),
                trace_sha256=fingerprint(encode(reply["trace"])),
                outputs={k: fingerprint(v) for k, v in reply["artifacts"].items()})


def memory_kib(process):
    status = Path(f"/proc/{process.pid}/status").read_text().splitlines()
    return dict(rss=memory(status, "VmRSS"), peak=memory(status, "VmHWM"))


def measure(work, compiler, rounds, *, vectors=None, verify=check_tile, bias_only=False):
    """Both timers include saving the one changed file and reading the JSON reply."""
    trees = [work/"cold", work/"warm"]
    command = materialize(trees[0], compiler)
    sources = {p.name: p.read_text() for p in trees[0].glob("*.xdl")}
    materialize(trees[1], compiler)
    if vectors is None:
        vectors = stimulus()
    for tree in trees:
        (tree/"run.jsonl").write_text(vectors)
    msg = dict(version=1, top=command[1], libs=command[3::2],
               sim="run.jsonl", emit=["v", "sv"])
    schedule = list(steps(sources))
    if bias_only:
        schedule = [step for step in schedule if step[0] in ("bias", "undo_bias")]
    samples = {label: dict(cold=[], warm=[]) for label, *_ in schedule}
    previous = sources
    checks, usage = {}, {}
    with session(trees[1], compiler, errors=not bias_only) as warm:
        base = request(warm, msg)
        check(base, "base", set(), sources, verify, cold=True)
        usage["0"] = memory_kib(warm)
        for i in range(rounds):
            for j, (label, files, expected) in enumerate(schedule):
                count = i * len(schedule) + j
                replies = {}
                for mode in (("cold", "warm") if (i+j) % 2 == 0 else ("warm", "cold")):
                    start = perf_counter_ns()
                    if mode == "cold":
                        apply(trees[0], previous, files)
                        with session(trees[0], compiler, isinstance(expected, tuple)) as proc:
                            replies[mode] = request(proc, msg)
                            elapsed = perf_counter_ns() - start
                    else:
                        apply(trees[1], previous, files)
                        replies[mode] = request(warm, msg)
                        elapsed = perf_counter_ns() - start
                    samples[label][mode].append(elapsed)
                previous = files
                check(replies["cold"], label, expected, files, verify, cold=True)
                summary = check(replies["warm"], label, expected, files, verify)
                result = normalized(replies["cold"])
                if (result != normalized(replies["warm"])
                        or (label.startswith("undo_") and result != normalized(base))):
                    raise ValueError(f"{count+1} {label}: cold, warm or restored mismatch")
                row = dict(summary, response_sha256=fingerprint(result))
                if checks.setdefault(label, row) != row:
                    raise ValueError(f"{count+1} {label}: reply changed across rounds")
                if (count+1) % 100 == 0 or count+1 == rounds * len(schedule):
                    usage[str(count+1)] = memory_kib(warm)
    return dict(rounds=rounds, steps=checks, memory_kib=usage, times_ns=samples,
                vectors_sha256=fingerprint(vectors))
