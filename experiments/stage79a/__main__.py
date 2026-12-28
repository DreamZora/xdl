"""Measure full output paths in two independently screened windows."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import select
import subprocess
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Event
from time import monotonic, monotonic_ns

from ..stage74 import digest, sources
from ..stage74.report import require
from ..stage74systems import build
from ..stage78perf import preflight, choose, sample, ticks, load
from . import issues, summarize, PHASES, ORDERS


def measured(work, args, *, audit=None, error_sha256=None):
    # Use wait4 for this child only. Read schedstat before reaping the zombie.
    with TemporaryFile() as buf, TemporaryFile() as err:
        start = monotonic_ns()
        with subprocess.Popen(args, cwd=work, stdout=buf, stderr=err) as child:
            fd = os.pidfd_open(child.pid)
            try:
                poll = select.poll()
                poll.register(fd, select.POLLIN)
                if not poll.poll(60000):
                    child.kill()
                    raise TimeoutError(args)
                wall = monotonic_ns()-start
                path = Path("/proc") / str(child.pid)
                cpu = int((path / "stat").read_text().split(") ")[1].split()[36])
                wait = int((path / "schedstat").read_text().split()[1])
                # Audit the exited child after stopping the wall clock, but
                # before wait4 releases its PID and scheduling attributes.
                extra = audit(child.pid) if audit is not None else {}
                _, status, usage = os.wait4(child.pid, 0)
                child.returncode = os.waitstatus_to_exitcode(status)
                err.seek(0)
                buf.seek(0)
                raw = buf.read()
                if error_sha256 is None:
                    require(child.returncode == 0 and not err.read(), args[-2:])
                else:
                    require(child.returncode == 1 and not raw and sha256(err.read()).hexdigest() == error_sha256,
                            "wrong first error")
                return dict(**extra, wall=wall, cpu=cpu, wait=wait, rss=usage.ru_maxrss,
                            cpu_ns=round(1e9*(usage.ru_utime+usage.ru_stime))), raw
            finally:
                os.close(fd)


def prepare(base, exe):
    data = {}
    systems = build(base, exe, before=True)
    for name in PHASES:
        case = systems[name]
        directory = Path(case["top"]).parent
        args = [Path(case["top"]).name]
        for lib in case["libs"]:
            args += ["--lib", str(Path(lib).relative_to(directory))]
        for key, path in case["images"].items():
            args += ["--image", f"{key}={Path(path).relative_to(directory)}"]
        data[name] = directory, args, dict(inputs=sources(case), artifacts={}, controls={})
    return data


def deliver(item, name, binary, controls=False, *, audit=None):
    folder, args, meta = item
    files = meta["artifacts"]
    cmd = [binary, *args]
    *outputs, mapping = PHASES[name]
    flags = ["--verify-map", mapping]
    stats = {}
    for kind in (*outputs, mapping):
        target = folder/kind
        target.unlink(missing_ok=True)
        stats[kind], out = measured(folder, [*cmd, "--emit", kind, "-o", kind], audit=audit)
        info = dict(bytes=target.stat().st_size, sha256=digest(target))
        require(not out and info["bytes"] and files.setdefault(kind, info) == info, kind)
    for fmt in sorted(outputs):
        flags.extend(["--verify-"+fmt, fmt])
    stats["verify"], raw = measured(folder, cmd+flags, audit=audit)
    result = json.loads(raw)
    require(result.get("ok") and result["verified"] == ["map", *sorted(outputs)], "verification")
    require(meta.setdefault("reply", sha256(raw).hexdigest()) == sha256(raw).hexdigest(), "reply")
    if controls:
        negative_controls(folder, cmd, flags, meta["controls"])
    return stats


def negative_controls(folder, cmd, flags, observed):
    for name, path, expected in (("space", flags[1], b""), ("stale", flags[1], b"E_STALE_MAP"),
                                  ("file", "sv", b"E_STALE_RTL")):
        path = folder/path
        original = path.read_bytes()
        if name == "stale":
            altered = original.replace(b'"source_comments": true', b'"source_comments": false')
        else:
            altered = original+b" " if name == "space" else original[:-1]
        require(altered != original, name)
        try:
            path.write_bytes(altered)
            p = subprocess.run(cmd+flags, cwd=folder, capture_output=True, timeout=60)
            if expected:
                require(p.returncode == 1 and not p.stdout and expected in p.stderr, p.stderr[:180])
            else:
                require(p.returncode == 0 and not p.stderr and json.loads(p.stdout)["ok"], name)
            stamp = sha256(p.stdout + b"\x00" + p.stderr).hexdigest()
            require(observed.setdefault(name, stamp) == stamp, name)
        finally:
            path.write_bytes(original)


def watch(group, available, done, *, record=None):
    os.sched_setaffinity(0, {min(available-set(group))})
    result = []
    if record is not None:
        record["monitor"] = sorted(os.sched_getaffinity(0))
    prior, start = ticks(), monotonic()
    while True:
        row = sample()
        row["seconds"] = monotonic()-start
        last = done.is_set()
        if (result and len(result) % 5 == 0) or last:
            current = ticks()
            row["siblings"] = load(prior, current, group[1:])
            prior = current
        result.append(row)
        if last:
            return result
        done.wait(1)


def policy(cpu):
    root = Path(f"/sys/devices/system/cpu/cpu{cpu}/cpufreq")
    return {k: (root / k).read_text().strip() for k in
            ("scaling_governor", "scaling_driver", "scaling_max_freq", "scaling_min_freq")}


def measure(data, binaries, *, audit=None):
    env = preflight()
    row = dict(preflight=env)
    decision = choose(env)
    if decision["reasons"]:
        return row
    cpu = decision["cpu"]
    allowed = os.sched_getaffinity(0)
    row.update(cpu=cpu, policy=policy(cpu), runs={})
    done = Event()
    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(watch, decision["best_group"], allowed, done,
                           record=row if audit is not None else None)
        try:
            os.sched_setaffinity(0, {cpu})
            for name, item in data.items():
                runs = row["runs"][name] = []
                for order in ORDERS:
                    values = {k: deliver(item, name, binaries[k], audit=audit) for k in order}
                    runs.append(dict(order=order, values=values))
        finally:
            done.set()
            os.sched_setaffinity(0, allowed)
            row["samples"] = task.result()
    row["end_policy"] = policy(cpu)
    return row


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("preview", "candidate", "out"):
        cli.add_argument("--"+key, type=Path, required=True)
    args = cli.parse_args()
    a, b = args.preview.resolve(strict=True), args.candidate.resolve(strict=True)
    refs = json.loads((Path(__file__).parents[1]/"stage77/rc1/unified.json").read_bytes())
    stamps = [refs[k]["compiler"] for k in ("baseline", "package")]
    require([digest(a), digest(b)] == stamps, "wrong release")
    args.out.mkdir(parents=True)
    with TemporaryDirectory() as tmp:
        data = prepare(Path(tmp), a)
        for name, item in data.items():
            for binary in (a, b):
                deliver(item, name, binary, True)
        for i in (1, 2):
            row = measure(data, dict(A=a, B=b, R=a))
            row["binaries"] = stamps
            row["cases"] = {k: v[2] for k, v in data.items()}
            require([digest(a), digest(b)] == stamps, "changed executable")
            (args.out/f"{i}.json").write_text(json.dumps(row, sort_keys=True)+"\n")
            print(i, issues(row), flush=True)
            for name, report in summarize(row).items():
                print(name, report["total"], flush=True)


if __name__ == "__main__":
    main()
