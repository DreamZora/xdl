#!/bin/sh
set -eu
exec python3 - "$@" <<'PY'
from collections import deque
import json
from pathlib import Path
import subprocess
import sys

xumi, design, events = sys.argv[1:]
stimulus = Path(events).read_bytes()
trace = subprocess.check_output([xumi, design, "--events", "-"], input=stimulus)
pending = deque()
accepted = delivered = cancelled = 0
first = None

# The FIFO outputs are state-only: the preceding post-event values are
# the pre-edge values, except during reset, which cancels unconditionally.
for sample, (line, row) in enumerate(zip(stimulus.splitlines(), trace.splitlines()), 1):
    pins = json.loads(line)["inputs"]
    if pins["rst"]:
        cancelled += len(pending)
        pending.clear()
    else:
        if prev["r"] and not pins["r"] and before["valid"] and pins["take"]:
            expected = pending[0] if pending else None
            actual = before["receipt"]
            if actual != expected:
                first = dict(sample=sample, expected=expected, actual=actual)
                break
            pending.popleft()
            delivered += 1
        if not prev["w"] and pins["w"] and pins["push"] and before["space"]:
            pending.append(pins["ticket"])
            accepted += 1
    prev = pins
    before = json.loads(row)["after"]

if first:
    status, code = "counterexample", 1
elif pending:
    status, code = "pending", 3
elif not accepted:
    status, code = "not_triggered", 3
else:
    status, code = "sampled", 0

print(json.dumps(dict(status=status, accepted=accepted, delivered=delivered,
                      cancelled=cancelled, pending=list(pending), first=first)))
sys.exit(code)
PY
