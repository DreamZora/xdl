"""One Linux subreaper per command, including for parallel callers."""
import ctypes
import json
import os
from pathlib import Path
import re
import resource
import signal
from subprocess import DEVNULL, Popen, TimeoutExpired
import sys
from time import monotonic, sleep

PARENT_DEATH_SIGNAL = 1
CHILD_SUBREAPER = 36
cancelled = None


def cancel(number, frame):
    global cancelled
    cancelled = number


def supervise(parent):
    # A process-global subreaper in the calling Python interpreter could steal
    # children of unrelated tasks. Keep both the flag and waitpid here.
    for number in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
        signal.signal(number, cancel)
    libc = ctypes.CDLL(None, use_errno=True)
    for option, value in ((CHILD_SUBREAPER, 1), (PARENT_DEATH_SIGNAL, signal.SIGTERM)):
        if libc.prctl(option, value, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "prctl")
    if os.getppid() != parent:
        raise RuntimeError("caller exited before launch")


def reap():
    # Also cover a descendant that changed session, or a driver which exited
    # successfully before its subprocesses. Once adopted, their PIDs stay ours
    # until waitpid. Re-check after each kill as the next generation is adopted.
    deadline = monotonic() + 5
    killed = set()
    while True:
        try:
            while os.waitpid(-1, os.WNOHANG)[0]:
                pass
        except ChildProcessError:
            return sorted(killed)
        if monotonic() >= deadline:
            raise RuntimeError("could not reap all tool descendants")
        for child in Path("/proc/thread-self/children").read_text().split():
            pid = int(child)
            os.kill(pid, signal.SIGKILL)
            killed.add(pid)
        sleep(0.005)


def sample(pid, stats):
    # Read only the direct tool while it is our child. Short commands may
    # finish before the first sample. Never infer a zero-byte stack from that.
    try:
        proc = Path("/proc") / str(pid)
        limits = (proc / "limits").read_text()
        status = (proc / "status").read_text()
    except OSError:
        return
    stack = re.search(r"^VmStk:\s+(\d+) kB", status, re.M)
    limit = re.search(r"^Max stack size\s+(\d+|unlimited)", limits, re.M)
    if stack and limit:
        stats["samples"] += 1
        stats["max_stack_map_kib"] = max(stats["max_stack_map_kib"] or 0, int(stack[1]))
        soft = int(limit[1]) if limit[1].isdigit() else resource.RLIM_INFINITY
        if soft not in stats["stack_soft_bytes"]:
            stats["stack_soft_bytes"].append(soft)


def execute(request):
    with Path("stdout").open("wb") as out, Path("stderr").open("wb") as err:
        try:
            proc = Popen(request["argv"], cwd="work", stdin=DEVNULL, stdout=out,
                         stderr=err, start_new_session=True)
        except OSError as exc:
            return dict(returncode=None, launch_error=str(exc))
        deadline = monotonic() + request["timeout"]
        timed_out = False
        stats = dict(samples=0, max_stack_map_kib=None, stack_soft_bytes=[])
        try:
            while not cancelled and proc.poll() is None:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    timed_out = True
                    break
                if request.get("sample_resources"):
                    sample(proc.pid, stats)
                try:
                    proc.wait(timeout=min(0.1, remaining))
                except TimeoutExpired:
                    pass
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=5)
            orphans = reap()
    result = dict(returncode=proc.returncode, timeout=timed_out, cancelled=cancelled,
                  orphan_pids=orphans)
    if request.get("sample_resources"):
        stats["peak_rss_kib"] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        result["resources"] = stats
    return result


if __name__ == "__main__":
    supervise(int(sys.argv[1]))
    result = execute(json.loads(Path("request.json").read_bytes()))
    result["stack_bytes"] = resource.getrlimit(resource.RLIMIT_STACK)
    Path("observation.json").write_text(json.dumps(result, indent=2) + "\n")
