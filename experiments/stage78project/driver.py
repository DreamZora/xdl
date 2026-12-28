"""One-shot and one-request-per-line visitors to the same static xdl."""

from contextlib import contextmanager
import json
import select
import subprocess

from . import LIB, LOCK, PKG, require

ENV = {"LC_ALL": "C", "PATH": "/no-such-tools"}
TARGETS = ["sources", "source-graph", "extension-lock", "v", "sv", "ir", "signature",
           "map", "netmap", "timing", "rtlil", "gates"]


def run(compiler, work, *args, success=True):
    result = subprocess.run([compiler, *args], cwd=work, env=ENV, text=True,
                            capture_output=True, timeout=20)
    if success:
        require(result.returncode == 0, (args, result.stderr))
        return result.stdout
    return result


def options(root=LIB, second=None):
    args = ["Panel.xdl", "--extension", PKG, "--extension-lock", LOCK, "--library-root", root]
    if second:
        args.extend(["--library-root", second])
    return args


def lock(compiler, work):
    text = run(compiler, work, "--extension", PKG, "--emit", "extension-lock")
    (work/LOCK).write_text(text)
    return text


def request(**args):
    default = dict(version=1, top="Panel.xdl", library_roots=[LIB], extensions=[PKG],
                   extension_lock=LOCK, sim="test.jsonl", emit=TARGETS)
    return {**default, **args}


@contextmanager
def session(compiler, work):
    proc = subprocess.Popen([compiler, "--session-v1"], cwd=work, env=ENV,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    with proc:
        failed = False

        def send(row):
            nonlocal failed
            proc.stdin.write((json.dumps(row)+"\n").encode())
            proc.stdin.flush()
            require(select.select([proc.stdout], [], [], 20)[0], "session timeout")
            result = json.loads(proc.stdout.readline())
            failed |= not result["ok"]
            return result

        try:
            yield send
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise
        require(proc.returncode == int(failed) and proc.stdout.read() == b"" and proc.stderr.read() == b"",
                "unexpected session output")
