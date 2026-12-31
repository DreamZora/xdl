"""Replay the same edits in two instrumented sessions and two release sessions."""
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
from ..stage86edges.__main__ import compilers
from ..stage86edits import sha, wire
from ..stage86edits.measure import exchange
from ..stage86import import PATCH
from ..stage86phases import COMMIT
from ..stage86reuse.count import compile_probe
from . import ARCHIVE, schedule, verify


def read_markers(proc):
    result = []
    signal.alarm(15)
    try:
        while (line := proc.stderr.readline()) != b".\n":
            require(line.startswith((b"+", b"?")), ("missing marker or unexpected stderr", line))
            result.append(line.decode().rstrip("\n"))
    finally:
        signal.alarm(0)
    return result


def provenance(releases, probes):
    ids = {k: digest(path) for k, path in releases.items()}
    require(ids == compilers(PATCH), "wrong release")
    sources = ("src/project.rs", "src/project/connections.rs", "src/session/v1.rs")
    return dict(commit=COMMIT, patch=digest(PATCH), releases=ids,
                probes={k: digest(path) for k, path in probes.items()},
                sources={k: {p: digest(path.parents[2]/p) for p in sources} for k, path in probes.items()})


def run(folder, releases, probes):
    inputs = provenance(releases, probes)
    rows, replies = [], {}
    with ExitStack() as stack:
        sessions = {k: stack.enter_context(launch(path, folder)) for k, path in (releases | probes).items()}
        previous = set()
        for step, _, _ in schedule():
            files, request = step.files, wire(step.request)
            for stale in previous - files.keys():
                (folder/stale).unlink()
            write(folder, files)
            previous = files.keys()
            hot = {k: exchange(proc, request) for k, proc in sessions.items()}
            require(len(set(hot.values())) == 1, ("different live replies", step.name))
            observed = {k: read_markers(sessions[k]) for k in probes}
            cold = []
            for path in releases.values():
                with TemporaryDirectory() as tmp:
                    write(Path(tmp), files)
                    with launch(path, tmp) as proc:
                        raw = exchange(proc, request)
                        finish(proc, not decode(raw)["ok"])
                        cold.append(raw)
            require(cold[0] == cold[1], ("different cold replies", step.name))
            for raw in (hot["rc2"], cold[0]):
                replies[sha(raw)] = raw.decode()
            rows.append(dict(name=step.name, inputs=fingerprint([step.request, files]),
                             hot=sha(hot["rc2"]), cold=sha(cold[0]), **observed))
        for proc in sessions.values():
            finish(proc, True)
    require(inputs == provenance(releases, probes), "program or probe changed")
    return dict(inputs=inputs, rows=rows, replies=replies)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("rc2", "candidate", "original", "imported", "out"):
        cli.add_argument("--" + name, type=Path)
    args = cli.parse_args()
    if not any(vars(args).values()):
        data = decode(gzip.decompress(ARCHIVE.read_bytes()))
    elif args.rc2 and args.candidate and bool(args.original) == bool(args.imported):
        releases = dict(rc2=args.rc2.resolve(), candidate=args.candidate.resolve())
        signal.signal(signal.SIGALRM, timeout)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            if args.original:
                probes = dict(original=args.original.resolve(), imported=args.imported.resolve())
            else:
                probes = dict(original=compile_probe(root/"original", False),
                              imported=compile_probe(root/"imported", True, PATCH))
            data = run(root, releases, probes)
    else:
        cli.error("supply both releases and optionally both debug builds, or no options")
    verify(data)
    if args.out:
        with args.out.open("xb") as stream:
            stream.write(gzip.compress(encoded(data), mtime=0))
    elif args.rc2:
        archive = decode(gzip.decompress(ARCHIVE.read_bytes()))
        # Debug paths are embedded in local builds. Compare instrumented source digests instead.
        archive["inputs"]["probes"] = data["inputs"]["probes"]
        require(encoded(archive) == encoded(data), "archive differs")
    print(f"{len(data['rows'])} steps, {len(data['replies'])} distinct response frames")


if __name__ == "__main__":
    main()
