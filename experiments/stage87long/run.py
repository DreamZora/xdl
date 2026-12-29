"""Run persistent sessions with isolated per-request controls and independent process samples."""
import argparse
import gzip
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage72 import require
from ..stage74 import digest, encoded
from ..stage83legacy import read
from ..stage86phases.build import binary
from ..stage87counter.__main__ import child
from ..stage87decode import STATIC, sha
from . import hashes, packet, schedule


def memory(pid, *, details=False):
    root = Path(f"/proc/{pid}")

    def read_fields(path, match):
        fields = {}
        for line in path.read_text().splitlines():
            key, _, value = line.partition(":")
            if key in match:
                fields[key] = int(value.split()[0])
        return fields

    sizes = read_fields(root/"smaps_rollup", ("Private_Clean", "Private_Dirty", "Rss", "Pss"))
    high = read_fields(root/"status", ("VmHWM",))
    split = dict(clean=sizes["Private_Clean"], dirty=sizes["Private_Dirty"]) if details else {}
    return dict(**split, pid=pid, start=int((root/"stat").read_text().rsplit(")", 1)[1].split()[19]),
                private=sizes["Private_Clean"]+sizes["Private_Dirty"], rss=sizes["Rss"],
                pss=sizes["Pss"], peak=high["VmHWM"], fds=len(list((root/"fd").iterdir())))


def send(proc, req, expected, note):
    proc.stdin.write(req)
    proc.stdin.flush()
    got = proc.stdout.readline()
    require(got == expected, f"{note}: got {got[:400]} expected {expected[:400]}")
    return got


def release(root, exe):
    samples = []
    with child(root, exe, 1) as proc:
        for i, step in schedule():
            req, files, hot, cold = packet(i, step)
            save(root, files)
            live = send(proc, req, hot, (i, step.name, "hot"))
            measured = memory(proc.pid)
            with child(root, exe, int(bool(step.fault))) as fresh:
                independent = send(fresh, req, cold, (i, step.name, "fresh"))
            samples.append(dict(cycle=i, step=step.name, memory=measured,
                                hashes=hashes(req, files, live, independent)))
    return samples


def save(root, files):
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(data)


def trace(root, exe):
    rows = []
    with child(root, exe, 1) as proc:
        for i, step in schedule():
            req, files, hot, _ = packet(i, step)
            save(root, files)
            reply = send(proc, req, hot, (i, step.name, "probe"))
            marker = proc.stderr.readline().decode().strip()
            require(marker == step.branch, f"{i} {step.name}: wrong branch {marker}")
            rows.append([marker, sha(reply)])
    return rows


def acquire(name, exe, probe=None):
    tool = digest(exe)
    record = dict(name=name, compiler=tool)
    if probe:
        receipt = read(probe / "probe.json")
        require(receipt["probe"] == digest(probe / "probe") and receipt["baseline"] == tool,
                "probe identity")
        with TemporaryDirectory() as temp:
            record.update(probe=receipt, markers=trace(Path(temp), probe / "probe"))
        require(receipt["probe"] == digest(probe / "probe"), "probe changed")
    else:
        require(tool == STATIC, "wrong baseline")
    with TemporaryDirectory() as temp:
        record.update(samples=release(Path(temp), exe))
    require(digest(exe) == tool, "program changed")
    return record


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("name", choices=["rc2", "86e", "86f"])
    cli.add_argument("work", type=Path)
    cli.add_argument("--probe", type=Path)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    if (args.name == "rc2") == bool(args.probe) or args.out.exists():
        cli.error("new output file required, supply --probe only with 86e/86f")
    target = binary(args.work) if args.probe else args.work
    result = acquire(args.name, target.resolve(), args.probe.resolve() if args.probe else None)
    with args.out.open("xb") as archive:
        archive.write(gzip.compress(encoded(result), mtime=0))
    print(args.name, len(result["samples"]), "pairs")
