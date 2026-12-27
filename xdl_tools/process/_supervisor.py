"""One Linux subreaper per command, including for parallel callers."""
import ctypes
import json
import os
from pathlib import Path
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


def execute(request):
    with Path("stdout").open("wb") as out, Path("stderr").open("wb") as err:
        try:
            proc = Popen(request["argv"], cwd="work", stdin=DEVNULL, stdout=out,
                         stderr=err, start_new_session=True)
        except OSError as exc:
            return dict(returncode=None, launch_error=str(exc))
        deadline = monotonic() + request["timeout"]
        timed_out = False
        try:
            while not cancelled and proc.poll() is None:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    timed_out = True
                    break
                try:
                    proc.wait(timeout=min(0.1, remaining))
                except TimeoutExpired:
                    pass
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=5)
            orphans = reap()
    return dict(returncode=proc.returncode, timeout=timed_out, cancelled=cancelled,
                orphan_pids=orphans)


if __name__ == "__main__":
    supervise(int(sys.argv[1]))
    result = execute(json.loads(Path("request.json").read_bytes()))
    result["stack_bytes"] = resource.getrlimit(resource.RLIMIT_STACK)
    Path("observation.json").write_text(json.dumps(result, indent=2) + "\n")
