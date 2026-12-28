"""Check complete CLI and V1 responses with unavailable Linux path probes."""
import argparse
import json
from pathlib import Path
from shutil import copytree, which
import subprocess
from tempfile import TemporaryDirectory

from ..stage54perf.fixture import line, require
from ..stage54perf.probe import ENV


def compare(work, old, new, label, args, *, request=b"", error=None):
    def run(command):
        result = subprocess.run(command, input=request, cwd=work, env=ENV, timeout=15,
                                capture_output=True)
        return result.returncode, result.stdout, result.stderr

    expected = run([old, *args])
    status, data, stderr = expected
    if error is not None:
        require(status > 0 and not data and error in stderr, (label, stderr))
    else:
        require(status == 0 and data and not stderr, (label, stderr))
    require(run([new, *args]) == expected, (label, "direct"))
    for fault in ("ENOSYS", "EPERM"):
        trace = work / "trace.log"
        actual = run([which("strace"), "-qq", "-o", trace, "-e", "trace=openat2",
                      "-e", f"inject=openat2:error={fault}", new, *args])
        require(actual == expected, (label, fault, actual[0], actual[2]))
        calls = trace.read_text().splitlines()
        require(calls and all(fault in call and "INJECTED" in call for call in calls), calls)
    print(label, "unchanged: direct, ENOSYS, EPERM")
    return data


def verify(work, old, new):
    require(which("strace"), "strace required")
    copytree(Path(__file__).resolve().parents[2] / "examples/stage54bind", work)
    dirs = ["--extension", "local"]
    locked = [*dirs, "--extension-lock", "bank.lock"]
    lock = compare(work, old, new, "lock", [*dirs, "--emit", "extension-lock"])
    (work / "bank.lock").write_bytes(lock)
    args = ["Bank.xdl", *locked, "--device", "lab", "--emit", "binding"]
    binding = compare(work, old, new, "binding", args)
    request = line(dict(version=1, top="Bank.xdl", extensions=["local"],
                        extension_lock="bank.lock", sim="short.jsonl", emit=["sv"]))
    result = compare(work, old, new, "V1", ["--session-v1"], request=2 * request)
    cold, warm = map(json.loads, result.splitlines())
    require(cold["ok"] and warm["ok"] and not warm["rebuilt"] and warm["reused"]
            and warm["trace"][-1]["checked"] == 4, "incomplete V1 checks")
    member = work / "local/SampleReg.xdl"
    good = member.read_bytes()
    member.write_bytes(good.replace(b"enable ?", b"stored ?"))
    require(member.read_bytes() != good and member.stat().st_size == len(good), "missing mutation")
    compare(work, old, new, "same-size edit", args, error=b"E_LOCK")
    member.write_bytes(good)
    other = work / "moved.xdl"
    member.rename(other)
    member.symlink_to(other)
    compare(work, old, new, "file link", args, error=b"E_EXTENSION")
    member.unlink()
    other.rename(member)
    require(compare(work, old, new, "restored", args) == binding, "binding changed")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--old", type=Path, required=True)
    cli.add_argument("--compiler", type=Path, required=True)
    options = cli.parse_args()
    with TemporaryDirectory() as tmp:
        verify(Path(tmp) / "bank", options.old.resolve(strict=True),
               options.compiler.resolve(strict=True))
