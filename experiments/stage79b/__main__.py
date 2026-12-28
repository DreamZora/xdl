"""Run in private working directories. The probe writes a process-local phases.json."""
import argparse
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import subprocess
from tempfile import TemporaryDirectory

from ..stage74 import digest
from ..stage74.report import require
from ..stage78perf import sample
from ..stage79a import PHASES
from ..stage79a.__main__ import deliver, measured, policy, prepare
from . import HERE, ORDERS, REV, check


def invalid(folder, cmd, flags, seen):
    path = folder / flags[1]
    original = path.read_bytes()
    require(original.endswith(b"}\n"), "map format")
    try:
        for token, extra in (("duplicate key", b'"format":"unknown"'),
                             ("recursion limit", b'"x":' + b"["*128 + b"0" + b"]"*128)):
            path.write_bytes(original[:-2] + b"," + extra + b"}\n")
            p = subprocess.run(cmd + flags, cwd=folder, capture_output=True, timeout=60)
            require(p.returncode == 1 and not p.stdout and b"E_STALE_MAP" in p.stderr
                    and token.encode() in p.stderr, p.stderr[:180])
            stamp = sha256(p.stderr).hexdigest()
            require(seen.setdefault(token, stamp) == stamp, token)
    finally:
        path.write_bytes(original)


def measure(item, binary, flags):
    folder, args, meta = item
    mapping = flags[1]
    target = folder / mapping
    target.unlink()
    result = {}
    for mode, suffix in (("emit", ["--emit", mapping, "-o", mapping]), ("verify", flags)):
        report = folder / "phases.json"
        report.unlink(missing_ok=True)
        stats, stdout = measured(folder, [binary, *args, *suffix])
        if mode == "emit":
            require(not stdout and digest(target) == meta["artifacts"][mapping]["sha256"], mapping)
        else:
            require(sha256(stdout).hexdigest() == meta["reply"], "verification reply")
        if report.exists():
            stats["spans"] = json.loads(report.read_bytes())
        result[mode] = stats
    return result


def run(tmp, base, probe, cpu):
    binaries = dict(A=base, B=probe, R=base)
    stamps = [digest(p) for p in (base, probe)]
    row = dict(binaries=stamps, revision=REV, patch=digest(HERE/"probe.patch"),
               rust=subprocess.check_output(["rustc", "-Vv"], text=True),
               python=platform.python_version(), kernel=platform.release(),
               cpu=cpu, policy=policy(cpu), cases={}, runs={},
               model=next(s.split(": ", 1)[1] for s in Path("/proc/cpuinfo").read_text().splitlines()
                          if s.startswith("model name")))
    data = prepare(tmp, base)
    allowed = os.sched_getaffinity(0)
    try:
        os.sched_setaffinity(0, {cpu})
        for name, item in data.items():
            folder, args, meta = item
            row["cases"][name] = meta
            *outputs, mapping = PHASES[name]
            flags = ["--verify-map", mapping]
            for kind in sorted(outputs):
                flags.extend(["--verify-" + kind, kind])
            for binary in (base, probe):
                deliver(item, name, binary, True)
                invalid(folder, [binary, *args], flags, meta["controls"])
            runs = row["runs"][name] = []
            for order in ORDERS:
                load = sample()
                values = {k: measure(item, binaries[k], flags) for k in order}
                runs.append(dict(order=order, load=load, values=values))
                print(name, order, flush=True)
                for kind in outputs:
                    require(digest(folder/kind) == meta["artifacts"][kind]["sha256"], kind)
    finally:
        os.sched_setaffinity(0, allowed)
    row["end_policy"] = policy(cpu)
    require(stamps == [digest(p) for p in (base, probe)], "changed program")
    return row


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--build", type=Path)
    cli.add_argument("--cpu", type=int)
    cli.add_argument("--out", type=Path)
    cli.add_argument("--check", action="store_true")
    args = cli.parse_args()
    if args.check:
        row = json.loads(gzip.decompress((HERE/"samples.json.gz").read_bytes()))
    else:
        if args.build is None or args.cpu is None or args.out is None:
            cli.error("need --build --cpu --out")
        folder = args.build.resolve(strict=True)
        with TemporaryDirectory() as tmp:
            row = run(Path(tmp), folder/"base", folder/"probe", args.cpu)
        with args.out.open("xb") as f:
            f.write(gzip.compress(json.dumps(row, sort_keys=True).encode(), mtime=0))
    print(json.dumps(check(row), indent=2))


if __name__ == "__main__":
    main()
