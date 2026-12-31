"""An unpacked XDL and one Make project with no repository or network mount."""

from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import select
import shutil
import subprocess

from experiments.example_history import ROOT as SNAPSHOT

HERE = Path(__file__).resolve().parent
EXAMPLE = SNAPSHOT / "examples/stage81"
CWD = "/独立 工程"
TOP = "src/FrameCheck.xdl"
HELPER = "src/Fold.xdl"
MODEL = "status/StatusCell.v"
RULE = "libs/even/demo/Rule.xdl"
LOCK = "status.lock"
ARTIFACTS = ["v", "sv", "source-graph", "extension-lock", "map", "signature"]
FILES = ["logical.v", "logical.sv", "bound.v", "bound.sv", "binding.json", "sources.json",
         "trace.jsonl", "verified"]


def require(ok, why):
    if not ok:
        raise ValueError(why)


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def clone(source, out):
    return shutil.copytree(source, out, ignore=shutil.ignore_patterns("build"))


def tools(executable):
    elf = subprocess.check_output(["readelf", "-l", "-d", executable])
    require(b"INTERP" not in elf and b"NEEDED" not in elf, "need static xdl")
    prefix = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv",
              "--setenv", "PATH", "/tools:/bin", "--setenv", "LC_ALL", "C",
              "--ro-bind", executable, "/tools/xdl"]
    # Mount the shell and three tools plus their runtime dependencies.
    libs = set()
    for tool in ("make", "sh", "mkdir", "rm"):
        path = Path(shutil.which(tool)).resolve()
        prefix.extend(["--ro-bind", path, f"/bin/{tool}"])
        raw = subprocess.check_output(["ldd", path], text=True)
        libs.update(token for token in raw.split() if token.startswith("/"))
    for lib in sorted(libs):
        prefix.extend(["--ro-bind", lib, lib])
    return prefix


def box(prefix, project, *args):
    return [*prefix, "--bind", project, CWD, "--chdir", CWD, *args]


def make(prefix, project, *args):
    return subprocess.run(box(prefix, project, "make", "-s", *args),
                          capture_output=True, timeout=30, text=True)


@contextmanager
def session(prefix, project):
    with subprocess.Popen(box(prefix, project, "xdl", "--session-v1"),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        failed = False

        def send(record):
            nonlocal failed
            proc.stdin.write((json.dumps(record)+"\n").encode())
            proc.stdin.flush()
            require(select.select([proc.stdout], [], [], 20)[0], "session timeout")
            line = proc.stdout.readline()
            require(line, "isolated session did not reply")
            result = json.loads(line)
            failed |= not result["ok"]
            return result

        try:
            yield send
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise
        require(proc.returncode == int(failed) and not proc.stdout.read() and not proc.stderr.read(),
                "incomplete V1 stream")
