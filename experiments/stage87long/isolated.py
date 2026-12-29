"""Keep each long-lived process on a private copy of its executable."""
import argparse
import gzip
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from ..stage72 import require
from ..stage74 import digest, encoded
from ..stage87counter.__main__ import child
from ..stage87decode import sha
from . import packet, schedule
from .run import memory, save, send


def inode(path):
    st = path.stat()
    return [st.st_dev, st.st_ino]


def collect(exe):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        copy = root / "xdl"
        copyfile(exe, copy)
        copy.chmod(0o500)
        signature = digest(exe)
        require(digest(copy) == signature and inode(exe) != inode(copy), "not a separate copy")
        rows = []
        with child(root, copy, 1) as proc:
            require(inode(Path(f"/proc/{proc.pid}/exe")) == inode(copy), "wrong program")
            for i, step in schedule():
                req, files, hot, _ = packet(i, step)
                save(root, files)
                reply = send(proc, req, hot, (i, step.name))
                rows.append(dict(cycle=i, step=step.name, reply=sha(reply),
                                 memory=memory(proc.pid, details=True)))
        require(digest(exe) == signature == digest(copy), "changed program")
        return dict(source=inode(exe), copy=inode(copy), compiler=signature, samples=rows)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("rc2", "previous", "candidate", "out"):
        cli.add_argument(name, type=Path)
    args = cli.parse_args()
    if args.out.exists():
        cli.error("choose a fresh .gz path")
    data = {name: collect(exe) for name, exe in
            (("rc2", args.rc2), ("86e", args.previous), ("86f", args.candidate))}
    with args.out.open("xb") as stream:
        stream.write(gzip.compress(encoded(data), mtime=0))
