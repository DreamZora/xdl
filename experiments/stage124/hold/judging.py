"""Keep public check feedback separate from the sealed ticket counters."""
from experiments.holdout import submitted
import json
from pathlib import Path
from shutil import copytree
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage96.runner import equal
from .checks import TICKETS, ticket_case
from .editor import packet
from .fixtures import HERE

FILES = [TICKETS["top"], *TICKETS["libs"]]
EDIT = HERE / "edit"
ANSWERS = submitted(HERE / "answers")
ARMS = ("diff", "plain")


def public(exe, path):
    command = [exe, "garage.xum", "--lib", "route.xum", "--lib", "lot.xum",
               "--sim", "-"]
    result = subprocess.run(command, cwd=path, timeout=30, capture_output=True, text=True,
                            input=(EDIT / "public.jsonl").read_text())
    if result.returncode:
        equal(result.returncode, 1, "compiler failure")
        return result.stderr.strip()
    summary = json.loads(result.stdout.splitlines()[-1])
    equal(summary, dict(status="ok", samples=4, checked=4, engine="interpreter"), "public")
    return "ok"


def score(exe, arm):
    root = ANSWERS / arm
    # Compare the complete packet in its original vocabulary, including locations.
    current = json.dumps(packet(exe, arm == "diff"))
    original = current.replace("/project/lot.xum", "/project/lot.xdl").replace(
        '"xumi-diff-v1"', '"xdl-diff-v1"')
    equal(json.loads(original), json.loads((root / "report.json").read_text()), arm)
    answer = root / "1"
    equal({p.name for p in answer.iterdir()}, {*FILES, "review.json"}, "answer contents")
    review = json.loads((answer / "review.json").read_text())
    review["affected"].sort()
    expected = dict(affected=[f"garage.{name}.tickets" for name in ("east", "employees", "west")],
                    extra_bits=3, extra_cycles=1)
    equal(review, expected, arm)
    edits = [name for name in FILES if (answer / name).read_bytes() != (EDIT / name).read_bytes()]
    public_result = public(exe, answer)
    equal(public_result, "ok", arm)
    attempts = [dict(review=review, files=edits, public=public_result)]
    with TemporaryDirectory() as tmp:
        work = copytree(answer, Path(tmp) / "answer")
        hidden = {w: ticket_case(exe, work, w, "answer") for w in (1, 3, 8)}
    return dict(attempts=attempts, hidden=hidden)


def garage_results(exe):
    result = {}
    for variant in ("original", "draft"):
        with TemporaryDirectory() as tmp:
            work = copytree(EDIT, Path(tmp) / "work")
            if variant == "draft":
                (work / "lot.xum").write_text((EDIT / "draft.xum").read_text())
            failure = public(exe, work)
            signal = "public_a expected=1 actual=0" if variant == "draft" else "public_b expected=0 actual=1"
            equal("E_MISMATCH: sample 2 phase=after signal=" + signal in failure, True, failure)
            result[variant] = dict(public=failure, **ticket_case(exe, work, 3, variant))
    for arm in ARMS:
        result[arm] = score(exe, arm)
    return result
