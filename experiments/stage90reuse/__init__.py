"""Three compiler lifetimes in the same Capture LSP workload."""
from hashlib import sha256
import json
from pathlib import Path

from ..editor.test_server import span
from ..stage86projects import IMAGE
from ..stage86projects.frozen import LEAF, WORKSPACE
from ..stage90editor.latency import STEPS, ROUNDS

HERE = Path(__file__).resolve().parent
CPU = (10, 12)
MODES = dict(A="process", R="process", S="snapshot", P="persistent")
ORDERS = ("ARPS", "RSAP", "SPRA", "PASR")
PROGRAM = json.loads((HERE.parent / "stage83build/rc2/results.json").read_bytes())[
    "builds"][0]["programs"]["static"]
INPUTS = ("Capture.xdl", LEAF, IMAGE)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def tree(root, pattern="*"):
    return {str(p.relative_to(root)): digest(p) for p in sorted(root.rglob(pattern)) if p.is_file()}


def schedule(window, rounds=ROUNDS):
    for turn in range(rounds):
        for i, step in enumerate(STEPS):
            order = ORDERS[(turn + i) % 4]
            for label in order[::-1] if window else order:
                yield label, step


def issues(step, root):
    """Full observable errors, including the caller and related definition."""
    if step == "leaf_error":
        code, path = "E_NAME", "Capture.filter.compare"
        primary, related = span(1, 26, 33), span(9, 13, 20)
        caller = "measure/Measure.xdl:10:14"
        message = "unknown or unreadable value missing in signal$level$$Threshold"
    elif step == "image_error":
        code, path = "E_IMAGE", "Capture.filter"
        primary, related = span(1, 0, 2), span(7, 41, 47)
        caller = "Capture.xdl:11:14"
        message = "image LIMITS: expected one hexadecimal word in Measure"
    else:
        return []
    location = dict(uri=(root / "measure/Measure.xdl").as_uri(), range=related)
    return [dict(code=code, range=primary, source="xdl", severity=1,
                 message=f"{message} {{}} in instance {path} called from {root / caller}",
                 data=dict(instance=path, params={}),
                 relatedInformation=[dict(location=location, message="Related source")])]


def update(trace, root, replies):
    # Keep versions, order, primary and secondary locations. Remove only
    # the workspace's randomized absolute prefix, outside the timed region.
    data = json.dumps(replies, sort_keys=True, ensure_ascii=False)
    data = data.replace(root.as_uri(), "file:///capture").replace(str(root), "/capture")
    trace.update((data + "\n").encode())


def expected_trace(rounds):
    root = Path("/fixture")
    trace = sha256()
    opened = {}
    for name in INPUTS:
        opened[name] = 1
        update(trace, root, [((root / n).as_uri(), v, []) for n, v in sorted(opened.items())])
    for step in STEPS * rounds:
        name = LEAF if step.startswith("leaf") else IMAGE
        opened[name] += 1
        update(trace, root, [((root / n).as_uri(), v, issues(step, root) if n == name else [])
                             for n, v in sorted(opened.items())])
    return trace.hexdigest()


def starts(mode, step, first):
    if mode == "persistent":
        return "+" if first else ""
    if mode == "snapshot":
        return "+-"
    return "+-" * (4 if step.endswith("_error") else 5)


def statuses(mode, rounds):
    # The final V1 status includes all previously reported errors in that PID.
    if mode == "persistent":
        return [1]
    result = []
    for step in ("open",) * 3 + STEPS * rounds:
        count = starts(mode, step, False).count("+")
        result.extend([0] * (count - 1))
        result.append(int(step.endswith("_error")))
    return result
