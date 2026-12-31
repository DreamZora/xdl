"""Run the frozen recovery sequence, then a fresh session with nested checks."""
import argparse
from contextlib import ExitStack
import gzip
from pathlib import Path
import signal
from tempfile import TemporaryDirectory

from xumi_tools.coverage import decode, require
from xumi_tools.project import digest, encoded
from ..stage74edits.measure import finish, launch, timeout
from ..stage86edges import fingerprint, write
from ..stage86edits import sha, wire
from ..stage86edits.measure import exchange
from ..stage86late.__main__ import read_markers
from ..stage86rollback import schedule
from ..stage86rollback.__main__ import locks
from . import ARCHIVE, PATCH, identity, verify
from .cases import edits


def provenance(static, probes):
    sources = ("src/project.rs", "src/project/connections.rs", "src/session/v1.rs", "src/vectors.rs")
    info = dict(static={k: digest(exe) for k, exe in static.items()},
                probes={k: digest(exe) for k, exe in probes.items()}, patch=digest(PATCH),
                sources={k: {src: digest(exe.parents[2]/src) for src in sources}
                         for k, exe in probes.items()})
    identity(info)
    return info


def replay(root, steps, keys, static, probes, replies=None):
    rows = []
    with ExitStack() as stack:
        sessions = {}
        for key in keys:
            for marked, exe in ((False, static[key]), (True, probes[key])):
                folder = root/(key + ("-marked" if marked else "-static"))
                folder.mkdir(parents=True)
                sessions[key, marked] = (folder, stack.enter_context(launch(exe, folder)))
        previous = set()
        for step in steps:
            files, request = step.files, wire(step.request)
            row = dict(name=step.name, inputs=fingerprint([step.request, files]))
            frames = {}
            for (key, marked), (folder, proc) in sessions.items():
                for stale in previous - files.keys():
                    (folder/stale).unlink()
                write(folder, files)
                raw = exchange(proc, request)
                if marked:
                    row[key] = read_markers(proc)
                require(frames.setdefault("hot", raw) == raw, ("hot difference", step.name, key))
            previous = files.keys()
            for key in keys:
                with TemporaryDirectory(dir=root) as tmp:
                    write(Path(tmp), files)
                    with launch(static[key], tmp) as proc:
                        raw = exchange(proc, request)
                        finish(proc, not decode(raw)["ok"])
                        require(frames.setdefault("cold", raw) == raw, ("cold difference", step.name, key))
            for mode, raw in frames.items():
                row[mode] = sha(raw)
                if replies is not None:
                    replies[row[mode]] = raw.decode()
            rows.append(row)
        for _, proc in sessions.values():
            finish(proc, True)
    return rows


def collect(root, static, probes):
    inputs = provenance(static, probes)
    previous = ("rc2", "first")
    rollback = replay(root/"rollback", (s for s, _, _ in schedule()), previous, static, probes)
    lock_results = {key: locks(static[key], root/"locks"/key) for key in previous}
    replies = {}
    rows = replay(root/"nested", edits(), ("rc2", "bounded", "first"), static, probes, replies)
    require(inputs == provenance(static, probes), "binary changed")
    return dict(inputs=inputs, rollback=rollback, locks=lock_results, rows=rows, replies=replies)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    keys = ("rc2", "bounded", "first")
    for name in keys:
        cli.add_argument("--" + name, nargs=2, metavar=("STATIC", "PROBE"), type=Path)
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    if not any(vars(args).values()):
        data = decode(gzip.decompress(ARCHIVE.read_bytes()))
    elif all(getattr(args, k) for k in keys):
        signal.signal(signal.SIGALRM, timeout)
        with TemporaryDirectory() as tmp:
            data = collect(Path(tmp), *({k: getattr(args, k)[i].resolve() for k in keys} for i in (0, 1)))
    else:
        cli.error("provide each pair of programs or run without options")
    verify(data)
    if args.out:
        with args.out.open("xb") as stream:
            stream.write(gzip.compress(encoded(data), mtime=0))
    elif args.rc2:
        prior = decode(gzip.decompress(ARCHIVE.read_bytes()))
        prior["inputs"]["probes"] = data["inputs"]["probes"]
        require(data == prior, "archive differs")
    print(f"{len(data['rollback'])} rollback steps, lock checks, {len(data['rows'])} nested edits verified")


if __name__ == "__main__":
    main()
