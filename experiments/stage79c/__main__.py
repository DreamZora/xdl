"""Matched verification only. Do not use these trials for version claims."""
import argparse
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import select
import subprocess
from tempfile import TemporaryDirectory, TemporaryFile
from time import monotonic_ns

from ..stage74 import digest
from ..stage74.report import require
from ..stage78perf import sample
from ..stage79a import PHASES
from ..stage79a.__main__ import deliver, policy, prepare
from ..stage79b import HERE as PREV, ORDERS, REV
from ..stage79b.__main__ import invalid

HERE = Path(__file__).resolve().parent


def verify(folder, cmd, mode, meta):
    with TemporaryFile() as stdout, TemporaryFile() as stderr:
        start = monotonic_ns()
        with subprocess.Popen(cmd, cwd=folder, stdout=stdout, stderr=stderr) as child:
            fd = os.pidfd_open(child.pid)
            try:
                poll = select.poll()
                poll.register(fd, select.POLLIN)
                if not poll.poll(60000):
                    child.kill()
                    raise TimeoutError(mode)
                wall = monotonic_ns() - start
                _, status, usage = os.wait4(child.pid, 0)
                child.returncode = os.waitstatus_to_exitcode(status)
            finally:
                os.close(fd)
        stdout.seek(0)
        stderr.seek(0)
        out, err = stdout.read(), stderr.read()
    if mode == "stale":
        require(child.returncode == 1 and not out and b"E_STALE_MAP" in err
                and sha256(b"\0"+err).hexdigest() == meta["controls"]["stale"], err[:200])
    elif mode == "duplicate":
        require(child.returncode == 1 and not out and b"duplicate key" in err
                and sha256(err).hexdigest() == meta["controls"]["duplicate key"], err[:200])
    else:
        require(not child.returncode and not err and sha256(out).hexdigest() == meta["reply"], mode)
    return dict(wall=wall, cpu_ns=round(1e9*(usage.ru_utime + usage.ru_stime)), rss=usage.ru_maxrss)


def collect(tmp, base, trial, cpu):
    binaries = dict(A=base, B=trial, R=base)
    expected = json.loads(gzip.decompress((PREV/"samples.json.gz").read_bytes()))
    row = dict(binaries=[digest(base), digest(trial)], cpu=cpu, revision=REV,
               policy=policy(cpu), patch=digest(HERE/"trial.patch"), cases={}, runs={},
               rust=subprocess.check_output(["rustc", "-Vv"], text=True))
    data = prepare(tmp, base)
    os.sched_setaffinity(0, {cpu})
    for name, item in data.items():
        folder, args, meta = item
        *outputs, mapping = PHASES[name]
        flags = ["--verify-map", mapping]
        for kind in sorted(outputs):
            flags.extend(["--verify-" + kind, kind])
        for binary in (base, trial):
            deliver(item, name, binary, True)
            invalid(folder, [binary, *args], flags, meta["controls"])
            require(meta == expected["cases"][name], "79b controls changed")
        row["cases"][name] = meta
        path = folder / mapping
        saved = path.read_bytes()
        cases = dict(canonical=saved, whitespace=saved+b" ",
                     stale=saved.replace(b'"source_comments": true', b'"source_comments": false'),
                     duplicate=saved[:-2]+b',"format":"unknown"}\n')
        reports = row["runs"][name] = {}
        for mode, value in cases.items():
            path.write_bytes(value)
            runs = []
            reports[mode] = dict(input=digest(path), runs=runs)
            for order in ORDERS:
                load = sample()
                values = {k: verify(folder, [binaries[k], *args, *flags], mode, meta) for k in order}
                runs.append(dict(order=order, load=load, values=values))
            require(digest(path) == reports[mode]["input"], mode)
            for kind in outputs:
                require(digest(folder/kind) == meta["artifacts"][kind]["sha256"], kind)
            print(name, mode, flush=True)
    require(row["binaries"] == [digest(base), digest(trial)], "changed program")
    row["end_policy"] = policy(cpu)
    return row


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--base", type=Path, required=True)
    cli.add_argument("--trial", type=Path, required=True)
    cli.add_argument("--cpu", type=int, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    with TemporaryDirectory() as tmp:
        report = collect(Path(tmp), args.base.resolve(strict=True), args.trial.resolve(strict=True),
                         args.cpu)
        with args.out.open("xb") as fp:
            fp.write(gzip.compress(json.dumps(report, sort_keys=True).encode(), mtime=0))


if __name__ == "__main__":
    main()
