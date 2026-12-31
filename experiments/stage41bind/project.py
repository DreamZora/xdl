"""Generate a project and its independently predicted trace from one arithmetic pipeline choice."""
import json
from hashlib import sha256
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from xumi_tools.project import build, digest, encoded
from ..evidence import snapshot
from ..stage30c.measure import run
from ..stage40b.project import check_failure

from . import MUL, PIPE, REVISION, caller, multiplier, require
from .traffic import reference, summary, transfers

TOP = """version = 1
top = "FixedPipe"
source = "FixedPipe.xum"

[params]
STAGES = {stages}

[dependencies]
mul = {{ path = "mul/xumi.toml", version = "1.0.0" }}

[tests]
transactions = "events.jsonl"
"""
CHILD = """version = 1
top = "Mul8"
source = "Mul8.xum"

[package]
name = "mul"
version = "1.0.0"
"""


def generate(directory, stages):
    events, _, _ = reference(stages)
    directory.mkdir(parents=True, exist_ok=False)
    child = directory/"mul"
    child.mkdir()
    (child/"Mul8.xum").write_text(multiplier(stages))
    (child/"xumi.toml").write_text(CHILD)
    (directory/"FixedPipe.xum").write_text(caller(stages))
    manifest = directory/"xumi.toml"
    manifest.write_text(TOP.format(stages=stages))
    with (directory/"events.jsonl").open("w") as f:
        for row in events:
            print(json.dumps(row, separators=(",", ":")), file=f)
    return manifest


def fault_targets(stages):
    # First operands are 64*64, then 64*(-64). A wrong core gives the old zero
    # or uses the following product while the first addend is still selected.
    first = 2*(stages+1)
    return dict(repin=(first, "y", 32, 0 if stages == 3 else 224),
                tag=(first, "seq_out", 1, 2),
                hold=(462 if stages == 3 else 464, "y", 4, 11),
                reset=(506 if stages == 3 else 526, "valid_out", 0, 1))


def faults(base, stages, compiler, normal):
    """Never modify a live dependency or lock. Retry every bad substitution on an isolated copy."""
    observed = {}
    other = 7 - stages
    with TemporaryDirectory() as tmp:
        directory = Path(tmp)/"bad"
        shutil.copytree(base, directory)
        manifest = directory/"xumi.toml"
        lock = directory/"xumi.lock"
        original = digest(lock)
        src = directory/"FixedPipe.xum"
        mul = directory/"mul/Mul8.xum"
        manifest.write_text(TOP.format(stages=other))
        error = check_failure(manifest, compiler, "E_CONSTRAINT")
        require(f"STAGES == {stages} failed" in str(error), str(error))
        observed["wrong_param"] = error.code
        manifest.write_bytes((base/"xumi.toml").read_bytes())
        edits = dict(repin=(mul, multiplier(stages), multiplier(other)),
                     tag=(src, "move3 ? tag2", "move3 ? tag1"),
                     reset=(src, "next full3 = rst ? 0", "next full3 = rst ? (ready_out ? 0 : full3)"))
        edits["hold"] = ((src, "move1 ? total : wide", "total") if stages == 3
                         else (mul, "advance ? total : saved", "total"))
        for name, target in fault_targets(stages).items():
            path, before, after = edits[name]
            text = path.read_text()
            require(text.count(before) == 1, f"outdated {name} mutation")
            path.write_text(text.replace(before, after))
            if path == mul:
                error = check_failure(manifest, compiler, "E_LOCK")
                require(error.context["changed"] == ["packages", "mul", "sha256", "mul/Mul8.xum"],
                        error.context)
                observed[name+"_locked"] = error.code
            failure = check_failure(manifest, compiler, "E_MISMATCH", repin=path == mul)
            report = failure.context["diagnostic"]
            event = report["event"]
            require((event["index"], event["signal"], event["expected"], event["actual"]) == target,
                    event)
            require(event["phase"] == "after" and event["inputs"]["clk"] == 1 and
                    report["secondary"]["line"] == target[0], report)
            require(digest(lock) == original, "wrong lock published")
            observed[name] = event
            path.write_text(text)

        restored = build(manifest, compiler, events=True, locked=True)
        require(restored == normal, "restoring dependency changed output")
    return observed


def replay(directory, compiler, stages, events, expected, trace, *, original=False):
    args = ["--events", "events.jsonl", "--batch-size", "256"]
    if original:
        with snapshot(REVISION, PIPE, MUL) as root:
            log = run(directory, compiler, root/PIPE, "--lib", root/MUL, *args)
    else:
        log = run(directory, compiler, "FixedPipe.xum", "--lib", "mul/Mul8.xum",
                  "-P", f"STAGES={stages}", *args)
    rows = [json.loads(line) for line in log.splitlines()]
    require(trace["sha256"] == sha256(encoded(rows)).hexdigest(), "different project and CLI outputs")
    end = dict(status="ok", engine="interpreter", events=len(events), checked=len(events))
    require(rows.pop() == end and len(rows) == len(events), "incomplete replay")
    for i, row in enumerate(rows, 1):
        require(row == dict(event=i, after=events[i-1]["expect"]), f"event {i}")
    actual = transfers(events, [r["after"] for r in rows])
    require(actual == expected, "wrong acceptance, first visibility, delivery or reset")
    return actual


def verify(directory, stages, compiler):
    compiler = compiler.resolve(strict=True)
    manifest = generate(directory, stages)
    normal = build(manifest, compiler, events=True, write_lock=True)
    locked = build(manifest, compiler, events=True, locked=True)
    require(locked == normal, "lock changed the build")
    graph = normal.artifacts["ir"]["definitions"]
    require(graph["FixedPipe"]["parameters"] == dict(STAGES=stages) and
            graph["Mul8"]["source"] == "mul/Mul8.xum", "unbound multiplier")
    events, expected, stats = reference(stages)
    trace = normal.report["units"]["@root"]["traces"]["transactions"]
    actual = replay(directory, compiler, stages, events, expected, trace)
    if stages == 3:
        replay(directory, compiler, stages, events, expected, trace, original=True)
    observed = faults(directory, stages, compiler, normal)
    (directory/"transactions.json").write_bytes(encoded(actual))
    files = {name: digest(directory/name) for name in
             ("FixedPipe.xum", "mul/Mul8.xum", "events.jsonl", "xumi.toml", "mul/xumi.toml", "xumi.lock")}
    return dict(files=files, stages=stages, trace=trace, statistics=stats, faults=observed,
                inputs=sha256(encoded([e["inputs"] for e in events])).hexdigest(), **summary(actual))
