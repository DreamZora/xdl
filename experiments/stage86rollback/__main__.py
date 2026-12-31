"""Record the same snapshots with release, count-only and clean processes."""
import argparse
from contextlib import ExitStack
import gzip
from pathlib import Path
import signal
from tempfile import TemporaryDirectory

from xumi_tools.coverage import decode, require
from xumi_tools.project import build, digest, encoded
from ..stage74edits.measure import finish, launch, timeout
from ..stage86accept.replay import reject
from ..stage86edges import fingerprint, snapshot, write
from ..stage86edges.__main__ import compilers
from ..stage86edits import sha, wire
from ..stage86edits.measure import exchange
from ..stage86late.__main__ import read_markers
from ..stage86phases import COMMIT
from . import ARCHIVE, NESTED, PATCH, schedule, verify


def locks(exe, root):
    folder, cache = root/"source", root/"cache"
    manifest, lock = folder/"xdl.toml", folder/"xdl.lock"
    write(folder, snapshot({}))
    build(manifest, exe, cache=cache, write_lock=True)
    base = digest(lock)
    write(folder, snapshot(NESTED))
    stale = reject(exe, folder, cache, "E_LOCK")
    update = reject(exe, folder, cache, "E_COMB_LOOP", update=True)
    write(folder, snapshot({}))
    warm, fresh = (build(manifest, exe, cache=c, locked=True) for c in (cache, None))
    states = [b.report["units"]["@root"].pop("state") for b in (warm, fresh)]
    require(warm == fresh and digest(lock) == base, "cache or lock changed on rollback")
    trace = warm.report["units"]["@root"]["traces"]["smoke"]["sha256"]
    return dict(base=base, stale=stale, update=update, restored=digest(lock), states=states, trace=trace)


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
        sessions = {}
        for k, path in (releases | probes).items():
            (folder/k).mkdir()
            sessions[k] = stack.enter_context(launch(path, folder/k))
        previous = set()
        for step, _, _ in schedule():
            files, request = step.files, wire(step.request)
            row = dict(name=step.name, inputs=fingerprint([step.request, files]))
            frames = {}
            for key, proc in sessions.items():
                for stale in previous - files.keys():
                    (folder/key/stale).unlink()
                write(folder/key, files)
                raw = exchange(proc, request)
                if key in probes:
                    row[key] = read_markers(proc)
                require(frames.setdefault("hot", raw) == raw, ("hot response", key, step.name))
            previous = files.keys()
            for path in releases.values():
                with TemporaryDirectory(dir=folder) as tmp:
                    write(Path(tmp), files)
                    with launch(path, tmp) as proc:
                        raw = exchange(proc, request)
                        finish(proc, not decode(raw)["ok"])
                        require(frames.setdefault("cold", raw) == raw, ("cold response", step.name))
            for mode, raw in frames.items():
                row[mode] = sha(raw)
                replies[row[mode]] = raw.decode()
            rows.append(row)
        for proc in sessions.values():
            finish(proc, True)
    checks = {k: locks(path, folder/"locks"/k) for k, path in releases.items()}
    require(inputs == provenance(releases, probes), "program or probe changed")
    return dict(inputs=inputs, rows=rows, replies=replies, locks=checks)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("rc2", "candidate", "original", "bounded", "out"):
        cli.add_argument("--" + key, type=Path)
    args = cli.parse_args()
    if not any(vars(args).values()):
        data = decode(gzip.decompress(ARCHIVE.read_bytes()))
    elif all((args.rc2, args.candidate, args.original, args.bounded)):
        signal.signal(signal.SIGALRM, timeout)
        with TemporaryDirectory() as tmp:
            data = run(Path(tmp), dict(rc2=args.rc2.resolve(), candidate=args.candidate.resolve()),
                       dict(original=args.original.resolve(), bounded=args.bounded.resolve()))
    else:
        cli.error("pass four programs or no arguments for offline verification")
    verify(data)
    if args.out:
        with args.out.open("xb") as stream:
            stream.write(gzip.compress(encoded(data), mtime=0))
    elif args.rc2:
        archived = decode(gzip.decompress(ARCHIVE.read_bytes()))
        archived["inputs"]["probes"] = data["inputs"]["probes"]
        require(encoded(data) == encoded(archived), "archive differs")
    print(f"{len(data['rows'])} edits, {len(data['replies'])} distinct response frames, lock replay passed")


if __name__ == "__main__":
    main()
