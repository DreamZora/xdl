"""Linux-only core scheduling for the launcher and its own child processes."""
from pathlib import Path

from ..stage74.report import require

HERE = Path(__file__).resolve().parent
LIMIT = 3


def private_group():
    import ctypes
    import os
    import platform

    require(platform.system() == "Linux" and platform.machine() == "x86_64", "Linux x86-64 required")
    # linux/prctl.h: PR_SCHED_CORE, GET, CREATE, SCOPE_THREAD.
    prctl = ctypes.CDLL(None, use_errno=True).prctl
    word = ctypes.c_ulong
    prctl.argtypes = [ctypes.c_int, word, word, word, word]

    def command(op, pid, ptr):
        if prctl(62, op, pid, 0, ptr):
            err = ctypes.get_errno()
            raise OSError(err, "PR_SCHED_CORE: " + os.strerror(err))

    def get(pid):
        value = ctypes.c_ulonglong()
        command(0, pid, ctypes.addressof(value))
        return value.value

    prior = get(0)
    command(1, 0, 0)
    cookie = get(0)
    require(cookie and cookie != prior, "failed to create private core group")

    def check(pid):
        # Never export the kernel's opaque cookie.
        require(get(pid) == cookie, "child escaped scheduling group")
        mask = sorted(os.sched_getaffinity(pid))
        require(len(mask) == 1 and mask == sorted(os.sched_getaffinity(0)), "wrong affinity")
        return dict(private_core=True, affinity=mask)

    return check
