"""One isolated workspace per invocation of an authoring or grading entry point."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic_ns

from ..stage133bind.sandbox import isolate


class Native:
    def __init__(self, exe: Path):
        self.exe = exe
        self.tools = []

    def __enter__(self):
        self.tmp = TemporaryDirectory(prefix="edit-196-")
        self.root = Path(self.tmp.name)
        self.prefix = [*isolate(self.exe, self.root), "/xumi"]
        return self

    def __exit__(self, *exc):
        self.tmp.cleanup()

    def run(self, *args):
        start = monotonic_ns()
        proc = subprocess.run([*self.prefix, *args], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=45)
        self.tools.append(dict(args=list(map(str, args)), wait_ns=monotonic_ns() - start,
                               raw=len(proc.stdout) + len(proc.stderr), exit=proc.returncode))
        if (proc.returncode < 0 or proc.returncode >= 101
                or proc.stderr.startswith(b"bwrap:") or b"panicked at" in proc.stderr):
            raise RuntimeError(f"isolated tool failed: {proc.returncode}: {proc.stderr[:800]!r}")
        return subprocess.CompletedProcess(args, proc.returncode,
                                           proc.stdout.decode(), proc.stderr.decode())
