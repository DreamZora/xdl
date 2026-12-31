"""Synchronous checks against a trusted, line-oriented Xumi V1 compiler."""

import json
import os
from selectors import DefaultSelector, EVENT_READ, EVENT_WRITE
import subprocess
from time import monotonic

MODES = ("process", "snapshot", "persistent")


class CompilerSession:
    """One LSP server owns the child. Only one complete manifest is in flight."""

    def __init__(self, compiler, mode="process", timeout=10):
        if mode not in MODES or (mode != "process" and os.name != "posix"):
            raise ValueError("compiler reuse requires POSIX pipes and a supported mode")
        self.command = [compiler, "--session-v1"]
        self.mode = mode
        self.timeout = timeout
        self._child = None

    def close(self, *, abort=False):
        child, self._child = self._child, None
        if child is not None:
            with child:
                child.stdin.close()
                if not abort:
                    # V1's final status aggregates all errors, including ones
                    # already corrected. Use each reply's own ok instead.
                    try:
                        child.wait(timeout=0.5)
                        return
                    except subprocess.TimeoutExpired:
                        pass
                child.kill()

    def run(self, scratch, request):
        payload = (json.dumps(request) + "\n").encode()
        status = None
        if self.mode == "process":
            proc = subprocess.run(self.command, cwd=scratch, timeout=self.timeout,
                                  input=payload, capture_output=True)
            if proc.returncode not in (0, 1):
                raise ValueError(f"unexpected compiler exit {proc.returncode}")
            status = proc.returncode == 0
            raw = proc.stdout
        else:
            if self._child is None:
                # Reusable children receive only absolute paths. They never
                # depend on the lifetime of a particular edit's scratch dir.
                self._child = subprocess.Popen(self.command, cwd=os.sep, bufsize=0,
                                               stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                               stderr=subprocess.DEVNULL)
                os.set_blocking(self._child.stdin.fileno(), False)
            raw = self._exchange(payload)
        reply = json.loads(raw)
        if (not isinstance(reply, dict) or type(reply.get("version")) is not int
                or reply["version"] != 1 or type(reply.get("ok")) is not bool
                or status is not None and reply["ok"] is not status):
            raise ValueError("invalid compiler reply")
        return reply

    def _exchange(self, payload):
        # Bound both directions. A hung child may not even consume the request.
        child = self._child
        pending = memoryview(payload)
        output = bytearray()
        deadline = monotonic() + self.timeout
        with DefaultSelector() as selector:
            selector.register(child.stdout, EVENT_READ)
            selector.register(child.stdin, EVENT_WRITE)
            while True:
                remaining = deadline - monotonic()
                if remaining <= 0 or not (events := selector.select(remaining)):
                    raise subprocess.TimeoutExpired(self.command, self.timeout)
                for key, mask in events:
                    if mask & EVENT_READ:
                        chunk = os.read(key.fd, 65536)
                        if not chunk:
                            raise ValueError("compiler closed the session before replying")
                        if pending:
                            raise ValueError("unexpected compiler output before request")
                        output.extend(chunk)
                        if b"\n" in chunk:
                            if chunk.find(b"\n") != len(chunk) - 1:
                                raise ValueError("expected one compiler reply")
                            return output
                    else:
                        try:
                            sent = os.write(key.fd, pending)
                        except BlockingIOError:
                            continue
                        pending = pending[sent:]
                        if not pending:
                            selector.unregister(child.stdin)
