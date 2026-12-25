"""Run a candidate on a fixed UART project and check the serial pins independently."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage6a.oracle import _check, _unique_object
from ..stage7a.runner import invoke, success
from ..syntax.verify_rtl import ToolFailure
from . import rtl, session
from .oracle import DIGEST, DIVISORS, FIFO, TOP, fingerprint, schedule, shorten

TARGETS = ("interpreter", "sv", "v")
CASES = ("frames", "burst", "reset", "fault")
SOURCES = {"UartTx.xdl": "6f71eb32d45833bd7336bf53abb34dc66ccfebcb5e081022cac203d90876c39d",
           "Fifo2.xdl": "a20b5ccb01baa84c2db143ce517df736f613f9791d33052a0f48bf6f3053d00c"}


def validate_inputs():
    if fingerprint() != DIGEST:
        raise ValueError("UART inputs, observations or frame schedule changed")
    for name, path in zip(SOURCES, (TOP, FIFO)):
        if sha256(path.read_bytes()).hexdigest() != SOURCES[name]:
            raise ValueError(f"review changed reference source: {name}")


def command(binary, div):
    return [binary, "UartTx.xdl", "--lib", "Fifo2.xdl", "-P", f"DIV={div}"]


def vectors(case, *, checks=False):
    rows = []
    for inputs, (ready, tx, new_ready, new_tx) in zip(case.inputs, case.expected, strict=True):
        row = dict(inputs=inputs)
        if checks:
            if ready is not None:
                row["before"] = dict(ready_in=ready, tx=tx)
            row["expect"] = dict(ready_in=new_ready, tx=new_tx)
        rows.append(json.dumps(row, separators=(",", ":")) + "\n")
    return "".join(rows)


def decode(lines):
    def pins(obj):
        if (not isinstance(obj, dict) or set(obj) != {"ready_in", "tx"}
                or any(type(v) is not int or v not in (0, 1) for v in obj.values())):
            raise ValueError(f"unexpected outputs: {obj!r}")
        return obj["ready_in"], obj["tx"]

    rows = []
    for i, line in enumerate(lines, 1):
        sample = json.loads(line, object_pairs_hook=_unique_object)
        if (set(sample) != {"before", "after", "sample"} or type(sample["sample"]) is not int
                or sample["sample"] != i or (sample["before"] is None) != (i == 1)):
            raise ValueError(f"invalid sample {i}: {line[:200]}")
        old = (None, None) if i == 1 else pins(sample["before"])
        rows.append((*old, *pins(sample["after"])))
    return rows


def trace(text, count, checked=0):
    lines = text.splitlines()
    if len(lines) != count + 1:
        raise ValueError(f"expected {count} samples and completion, got {len(lines)} lines")
    _check(lines[-1], dict(engine="interpreter", status="ok", samples=count, checked=checked),
           "completion")
    return decode(lines[:-1])


def check(case, rows):
    """For injected faults require the exact first mismatch, not just any failure."""
    if case.name != "fault":
        case.verify(rows)
        return {}
    index = 2 + 10 * case.div
    expected = (f"DIV={case.div} sample={index} frame=1 bit=stop tick={case.div}/{case.div} "
                f"after tx expected=1 actual=0 inputs={case.inputs[index-1]}")
    try:
        case.verify(rows)
    except ValueError as exc:
        if str(exc) != expected:
            raise
        return {"first_error": str(exc)}
    raise ValueError("short stop escaped detection")


def check_diagnostic(case, source, result):
    sample = 2 + 10 * case.div
    line, text = next((i, s) for i, s in enumerate(source.splitlines(), 1) if "drive tx =" in s)
    column = text.index("line") + 1
    prefix = (f"UartTx.xdl:{line}:{column}: E_MISMATCH: sample {sample} phase=after "
              "signal=tx expected=1 actual=0 inputs=")
    if result.returncode != 1 or not result.stderr.startswith(prefix):
        raise ValueError(f"expected exit 1 and {prefix}, got {result.returncode} {result.stderr[:240]}")
    inputs, _ = json.JSONDecoder(object_pairs_hook=_unique_object).raw_decode(result.stderr[len(prefix):])
    _check(json.dumps(inputs), case.inputs[sample-1], "fault inputs")
    # The compiler exits before writing the mismatching sample.
    before = decode(result.stdout.splitlines())
    if before != case.expected[:sample-1]:
        raise ValueError("wrong or incomplete samples preceding first fault")
    return prefix.split(": E_MISMATCH")[0]


def simulate(work, cmd, case, source):
    observations = {}
    for checks in (False, True):
        (work / "inputs.jsonl").write_text(vectors(case, checks=checks))
        result = invoke(work, cmd, "--sim", "inputs.jsonl")
        if checks and case.name == "fault":
            observations["driver"] = check_diagnostic(case, source, result)
        else:
            n = len(case.inputs)
            rows = trace(success(result), n, n if checks else 0)
            observations.update(check(case, rows))
    return observations


def exercise(work, binary, target, case):
    source = TOP.read_text()
    if case.name == "fault":
        source = shorten(source)
    (work / "UartTx.xdl").write_text(source)
    cmd = command(binary, case.div)
    if target == "interpreter":
        return simulate(work, cmd, case, source)
    design = success(invoke(work, cmd, "--emit", target))
    rows, stats = rtl.replay(work, design, target, case.inputs, synth=case.name == "frames")
    return {**check(case, rows), **stats, "rtl_bytes": len(design.encode())}


def edits(compiler):
    checks = []

    def replay(work, snapshot, designs):
        case = schedule("fault" if snapshot.fault else "frames", snapshot.div)
        cmd = command(compiler, case.div)
        observation = simulate(work, cmd, case, snapshot.source)
        for target, design in designs.items():
            rows, _ = rtl.replay(work, design, target, case.inputs, synth=False)
            result = check(case, rows)
            if result.get("first_error") != observation.get("first_error"):
                raise ValueError(f"{snapshot.name}: {target} disagrees on first failure")
        checks.append(dict(edit=snapshot.name, samples=len(case.inputs), **observation))

    result = session.verify(compiler, replay)
    if len(checks) != 6:
        raise ValueError("missing UART edit replay")
    return dict(**result, replays=checks)


def record(out, fn, *args):
    try:
        out.update(fn(*args), status="ok")
    except subprocess.TimeoutExpired as exc:
        out.update(status="timeout", error=str(exc))
    except (OSError, ToolFailure) as exc:
        out.update(status="tool_error", error=str(exc)[:500])
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        out.update(status="failed", error=str(exc)[:500])


def accept(binary):
    binary = binary.resolve()
    results = []
    report = dict(status="failed", results=results)
    try:
        validate_inputs()
        report.update(sha256=sha256(binary.read_bytes()).hexdigest(),
                      version=success(invoke(binary.parent, [binary], "--version")).strip(),
                      sources=SOURCES, oracle=DIGEST)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        report["error"] = str(exc)
        return report
    with TemporaryDirectory() as directory:
        work = Path(directory)
        (work / "Fifo2.xdl").write_text(FIFO.read_text())
        for div in DIVISORS:
            for name in CASES:
                case = schedule(name, div)
                for target in TARGETS:
                    row = dict(target=target, div=div, case=name, samples=len(case.inputs))
                    record(row, exercise, work, binary, target, case)
                    if name != "fault" and row["status"] == "ok":
                        row.update(case.counts)
                    results.append(row)
    row = dict(target="session")
    record(row, edits, binary)
    results.append(row)
    if len(results) == 25 and all(r["status"] == "ok" for r in results):
        report["status"] = "ok"
    return report
