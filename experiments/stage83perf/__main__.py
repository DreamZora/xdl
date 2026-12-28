"""Collect exactly one ordinary-user two-window series on fixed physical cores."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event

from ..stage74 import digest
from ..stage78perf import preflight
from ..stage79a import ORDERS, PHASES
from ..stage79a.__main__ import deliver, measured, policy, prepare, watch
from ..stage79b.__main__ import invalid
from ..stage79c.memory import inspect
from ..stage82cores import private_group
from ..stage82cpu import CORES, CPUS
from . import BASE, EXTRA, RSS_ORDERS, reference, require, variants


def flags(name):
    *outputs, mapping = PHASES[name]
    return ["--verify-map", mapping, *[a for fmt in sorted(outputs) for a in ("--verify-"+fmt, fmt)]]


def setup(data, binaries):
    expected = reference()
    for name, item in data.items():
        folder, args, meta = item
        for binary in binaries:
            deliver(item, name, binary, controls=True)
            invalid(folder, [binary, *args], flags(name), meta["controls"])
            require(meta == expected["cases"][name], name)
        for mode, value in variants((folder/PHASES[name][-1]).read_bytes()):
            (folder/mode).write_bytes(value)
    return check(data)


def check(data):
    changed = {}
    for name, (folder, _, meta) in data.items():
        inputs = meta["inputs"]
        for file, stamp in [*inputs["sources"], *inputs["images"].values()]:
            require(digest(folder/file) == stamp, file)
        for file, item in meta["artifacts"].items():
            require(digest(folder/file) == item["sha256"], file)
        changed[name] = {mode: digest(folder/mode) for mode in EXTRA}
    record = dict(cases={name: v[2] for name, v in data.items()}, variants=changed)
    require(record == reference(), "changed controls or workload")
    return record


def verify(folder, cmd, mode, meta, audit):
    error = None
    if mode == "stale":
        top = Path(cmd[1]).stem
        err = (f"{cmd[1]}:1:8: E_STALE_MAP: RTL map mismatch in options for {top} "
               f"(end column {8 + len(top)})\n").encode()
        require(sha256(b"\0"+err).hexdigest() == meta["controls"]["stale"], "stale diagnostic")
        error = sha256(err).hexdigest()
    elif mode == "duplicate":
        error = meta["controls"]["duplicate key"]
    else:
        require(mode == "reordered", mode)
    if audit is not None:
        values, out = measured(folder, cmd, audit=audit, error_sha256=error)
        del values["rss"]
        require(error or sha256(out).hexdigest() == meta["reply"], mode)
        return values
    p = subprocess.run(["/usr/bin/time", "-o", "max", "-f", "%M", *cmd],
                       cwd=folder, capture_output=True, timeout=60)
    if error:
        require(p.returncode == 1 and not p.stdout and sha256(p.stderr).hexdigest() == error, mode)
    else:
        require(p.returncode == 0 and not p.stderr and sha256(p.stdout).hexdigest() == meta["reply"], mode)
    rss = int((folder/"max").read_text().splitlines()[-1])
    require(rss > 0, "missing peak")
    return rss


def run(name, item, binary, audit):
    folder, args, meta = item
    cmd = [binary, *args]
    verify_cmd = cmd + flags(name)
    if audit is None:
        phases = {}
        for kind in PHASES[name]:
            (folder/kind).unlink()
            emit = [*cmd, "--emit", kind, "-o", kind]
            phases[kind] = inspect(folder, emit, "plain", "emit", meta)
        phases["verify"] = inspect(folder, verify_cmd, "plain", "verify", meta)
    else:
        phases = deliver(item, name, binary, audit=audit)
        for v in phases.values():
            del v["rss"]  # wait4 inherits the Python parent's high-water mark.
    # Keep the original filename even on failures, to match the full stderr.
    path = folder/PHASES[name][-1]
    canonical = folder/"canonical"
    path.rename(canonical)
    try:
        for mode in EXTRA:
            path.hardlink_to(folder/mode)
            try:
                phases[mode] = verify(folder, verify_cmd, mode, meta, audit)
            finally:
                path.unlink()
    finally:
        canonical.rename(path)
    return phases


def rounds(data, binaries, audit):
    result = {}
    for name, item in data.items():
        rows = result[name] = []
        for order in (ORDERS if audit else RSS_ORDERS):
            values = {k: run(name, item, binaries[k], audit) for k in order}
            rows.append(dict(order=order, values=values))
            print(name, len(rows), order, flush=True)
    return result


def timed(data, binaries, audit, index):
    env = preflight()
    require(all(group in env["groups"] for group in CORES), "unexpected topology")
    core = CORES[index]
    cpu = core[0]
    original = os.sched_getaffinity(0)
    row = dict(preflight=env, cpu=cpu, policy=policy(cpu))
    done = Event()
    with ThreadPoolExecutor(1) as pool:
        observer = pool.submit(watch, core, set(CPUS), done, record=row)
        try:
            os.sched_setaffinity(0, {cpu})
            row["runs"] = rounds(data, binaries, audit)
        finally:
            os.sched_setaffinity(0, original)
            done.set()
            row["samples"] = observer.result()
    row["end_policy"] = policy(cpu)
    return row


def identity(a, b):
    files = [Path(p) for p in ("Cargo.toml", "Cargo.lock", "build.rs")]
    files += sorted(Path("src").rglob("*.rs"))
    source = {str(p): digest(p) for p in files}
    return dict(binaries=[digest(a), digest(b)],
                rust=subprocess.check_output(["rustc", "-Vv"], text=True),
                source=sha256(json.dumps(source, sort_keys=True).encode()).hexdigest())


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--n4b-only", action="store_true")
    for key in ("base", "trial", "out"):
        cli.add_argument("--"+key, type=Path, required=True)
    args = cli.parse_args()
    require(os.geteuid() != 0, "use an ordinary account")
    a, b = args.base.resolve(strict=True), args.trial.resolve(strict=True)
    evidence = identity(a, b)
    require(evidence["binaries"][0] == BASE and digest(b) != BASE, "wrong base or identical builds")
    binaries = dict(A=a, B=b, R=a)
    args.out.mkdir(parents=True)
    audit = private_group()
    with TemporaryDirectory() as tmp:
        data = prepare(Path(tmp), a)
        setup(data, (a, b))

        def save(file, values):
            require(identity(a, b) == evidence, "changed build inputs or programs")
            record = dict(**evidence, **check(data), **values)
            with (args.out/file).open("xb") as f:
                f.write(gzip.compress(json.dumps(record, sort_keys=True).encode(), mtime=0))

        tasks = {"n4b": data["n4b"]} if args.n4b_only else data
        for i in (0, 1):
            print("window", i+1, flush=True)
            save(f"{i+1}.json.gz", timed(tasks, binaries, audit, i))
        print("peak KiB", flush=True)
        os.sched_setaffinity(0, {12})
        save("rss.json.gz", dict(cpu=12, runs=rounds(tasks, binaries, None)))


if __name__ == "__main__":
    main()
