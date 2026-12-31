"""Capture edits and the corresponding independent pre/post-edge expectations."""
from functools import cache
from hashlib import sha256
from itertools import islice
import json
from pathlib import Path

from ..stage86projects import oracle
from ..stage86projects.frozen import LEAF, WORKSPACE
from ..stage86accept import reference
from ..stage90reuse import INPUTS, ROUNDS, issues, update

HERE = Path(__file__).resolve().parent
MODES = dict(A="process", R="process", P="persistent")
STEPS = ("leaf_error", "strict", "restore")
BLOCKS = 4
IDLE = (1, 10, 60)
ORIGINAL = (WORKSPACE / LEAF).read_text()
TEXT = dict(leaf_error=ORIGINAL.replace(">= limit", ">= missing"),
            strict=ORIGINAL.replace(">= limit", "> limit"), restore=ORIGINAL)
FAILURE = ("leaf_error", "dead", *STEPS)
SWITCHES = ("original", "mismatch", "strict_full", "serial", "other_image", "missing",
            "serial", "strict_full", "original")


def schedule(index, rounds):
    order = "ARP"
    for turn in range(rounds):
        for step_index, step in enumerate(STEPS):
            pos = (turn + step_index) % len(order)
            labels = order[pos:] + order[:pos]
            for label in labels[::-1] if index else labels:
                yield label, step


def notices(root, rounds, failure=None):
    versions = {}
    steps = ("open",) * len(INPUTS) + STEPS * (rounds + 1)
    for i, step in enumerate(steps + (FAILURE if failure else ())):
        name = INPUTS[i] if step == "open" else LEAF
        uri = (root / name).as_uri()
        versions[uri] = versions.get(uri, 0) + 1
        expected = {u: [] for u in versions}
        if step == "dead":
            expected[(root / INPUTS[0]).as_uri()] = [failure]
        else:
            expected[uri] = issues(step, root)
        yield step, uri, versions[uri], [(u, v, expected[u]) for u, v in sorted(versions.items())]


def diagnostic_digest(rounds, failure):
    root = Path("/fixture")
    trace = sha256()
    for *_, replies in notices(root, rounds, failure):
        update(trace, root, replies)
    return trace.hexdigest()


@cache
def vectors(name):
    if name == "serial":
        return list(islice(reference().vectors("initial"), 28))
    rows = oracle(strict=name in ("strict", "strict_full"), image=name == "other_image")
    return list(islice(rows, 9)) if name in ("strict", "restore") else list(rows)


@cache
def expected(name):
    rows = vectors(name)
    trace = []
    for i, row in enumerate(rows):
        before = rows[i - 1]["expect"] if name == "serial" and i else row.get("before")
        trace.append(dict(sample=i + 1, before=before, after=row["expect"]))
    return trace + [dict(samples=len(rows), checked=len(rows), status="ok", engine="interpreter")]


def fingerprint(obj):
    return sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
