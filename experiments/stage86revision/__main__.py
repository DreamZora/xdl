"""Collect exact replies for each compiler and mode, or review a saved run."""
import argparse
import gzip
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from xumi_tools.coverage import decode, require
from xumi_tools.project import digest, encoded
from ..stage86edits import sha, wire
from ..stage86edges.__main__ import compilers
from ..stage86first import PATCH
from . import ARCHIVE, SUITES


def invoke(exe, root, requests):
    def line(req):
        paths = {str(root / p): text for p, text in req["overlays"].items()}
        return wire(dict(req, overlays=paths))

    payload = b"".join(line(req) for req in requests)
    proc = subprocess.run([exe, "--session-v1"], input=payload, cwd=root, capture_output=True, timeout=30)
    replies = proc.stdout.splitlines(keepends=True)
    require(len(replies) == len(requests) and all(r.endswith(b"\n") for r in replies),
            "incomplete replies")
    require(not proc.stderr and proc.returncode == int(any(not decode(r)["ok"] for r in replies)),
            "unexpected process result")
    return replies


def run(exes):
    ids = compilers(PATCH)
    require({k: digest(p) for k, p in exes.items()} == ids, "wrong compiler")
    data = dict(compilers=ids, suites={}, replies={})
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for name, schedule in SUITES.items():
            steps = list(schedule())
            requests = [req for _, req in steps]
            streams = {}
            for key, exe in exes.items():
                streams[key] = dict(hot=invoke(exe, folder, requests),
                                    cold=[invoke(exe, folder, [r])[0] for r in requests])
            require(streams["rc2"] == streams["candidate"], f"{name} changed reply")
            rows = []
            for i, (label, req) in enumerate(steps):
                row = dict(label=label, request=sha(wire(req)))
                for mode, replies in streams["rc2"].items():
                    row[mode] = sha(replies[i])
                    data["replies"][row[mode]] = replies[i].decode()
                rows.append(row)
            data["suites"][name] = rows
    require({k: digest(p) for k, p in exes.items()} == ids, "compiler changed")
    return data


def main():
    from .verify import verify

    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("rc2", "candidate", "out"):
        cli.add_argument("--" + key, type=Path)
    args = cli.parse_args()
    if args.rc2 and args.candidate:
        data = run(dict(rc2=args.rc2.resolve(), candidate=args.candidate.resolve()))
    elif not any(vars(args).values()):
        data = decode(gzip.decompress(ARCHIVE.read_bytes()))
    else:
        cli.error("provide --rc2 and --candidate, optionally --out, or no options")
    verify(data)
    if args.out:
        with args.out.open("xb") as output:
            output.write(gzip.compress(encoded(data), mtime=0))
    else:
        require(data == decode(gzip.decompress(ARCHIVE.read_bytes())), "changed evidence")
    print("150 overlay edits and 10 batch edits verified across two compilers and two session modes")


if __name__ == "__main__":
    main()
