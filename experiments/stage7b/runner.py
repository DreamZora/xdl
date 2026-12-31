"""Check 7b reports, failure locations and hardware invariance against one executable."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage6a.oracle import _unique_object, vectors_text, verify_trace
from ..stage6c.runner import board_args, equal, success, verify_error
from ..stage7a.oracle import pairs
from ..stage7a.runner import check_hierarchy, hierarchy, invoke
from . import session
from .oracle import BOARD, BOARD_ORIGIN, CASES, DIGEST, SKEWED, fingerprint

TERMS = ("trace_min_ns", "trace_max_ns", "setup_ns", "hold_ns", "skew_min_ns", "skew_max_ns")
TIMING = ("--emit", "timing")


def sources(obj, expected, label):
    actual = [(s["file"], s["line"], s["column"]) for s in obj["sources"]]
    equal(sorted(actual), sorted(expected), f"{label} sources")


def verify_budget(entry, expected):
    wanted = dict(port=expected.port, clock="clk", width=expected.width,
                  edge=expected.edge, direction=expected.direction,
                  min_ns=expected.min_ns, max_ns=expected.max_ns)
    equal({k: entry[k] for k in wanted}, wanted, expected.port)
    sources(entry, expected.sources, expected.port)
    if expected.terms:
        equal(entry["terms"], dict(zip(TERMS, expected.terms, strict=True)), "delay terms")
    elif "terms" in entry:
        raise ValueError("invented terms on a direct delay")


def verify_bindings(case, bindings):
    # A shared Lane definition still has two distinct physical call sites.
    width = case.width
    wide = width if case.name == "shared" else 2 * width
    leaf_clock = "sys" if case.name == "renamed" else "clk"
    wanted = {
        "Pair.narrow": (f"Lane$W${width}", "clk"),
        "Pair.wide": (f"Lane$W${wide}", "clk"),
        "Pair.narrow.counter": (f"Counter$W${width}", leaf_clock),
        "Pair.wide.counter": (f"Counter$W${wide}", leaf_clock),
    }
    equal(sorted(b["instance"] for b in bindings), sorted(wanted), "instance paths")
    for b in bindings:
        path = b["instance"]
        equal((b["definition"], b["port"], b["root_port"]), (*wanted[path], "clk"), path)
        sources(b, [loc for who, loc in case.requirements if who == path], path)


def verify_locations(case, bindings):
    files = {"Pair.xum": case.top, "Lane.xum": case.lane, "Counter.xum": case.leaf}

    def token(file, at):
        row = files[file].splitlines()[at["line"] - 1]
        return row[at["column"] - 1:at["end_column"] - 1]

    for b in bindings:
        path = b["instance"]
        name = path.rsplit(".", 1)[-1]
        parent, child = (("Lane.xum", "Counter.xum") if name == "counter"
                         else ("Pair.xum", "Lane.xum"))
        call = b["call"]
        equal((call["file"], b["file"]), (parent, child), f"{path} source files")
        equal(token(parent, call), name, f"{path} instance token")
        equal(token(child, b["declared_at"]), b["port"], f"{path} clock port token")
        for src in b["sources"]:
            # A frequency-only requirement must not force a 50% waveform.
            equal((src["period_ns"], src["explicit_waveform"]), ("10", False), path)


def verify_report(case, text):
    report = json.loads(text, object_pairs_hook=_unique_object)
    fields = dict(format="xumi-timing-v1", module="Pair", instance="Pair",
                  parameters={"W": case.width}, scenario="default", level="L0",
                  sta="not_run", exceptions=[], clock_relations="unverified",
                  unconstrained_clocks=[])
    equal({k: report[k] for k in fields}, fields, "report metadata")
    clock, = report["clocks"]
    equal([clock[k] for k in ("port", "period_ns", "frequency_hz", "rise_ns", "fall_ns")],
          ["clk", "10", "100000000", "0", "4"], "sole primary clock")
    sources(clock, [BOARD_ORIGIN], "clock")
    verify_bindings(case, report["clock_bindings"])
    verify_locations(case, report["clock_bindings"])
    budgets = report["io_budgets"]
    pending = {"a", "b", "rst", "en_a", "en_b"}
    for expected in case.budgets:
        actual, = [b for b in budgets if b["port"] == expected.port]
        verify_budget(actual, expected)
        pending.remove(expected.port)
    equal(len(budgets), len(case.budgets), "budget count")
    equal(sorted(report["unconstrained_io"]), sorted(pending), "missing I/O")
    return dict(bindings=len(report["clock_bindings"]),
                budgets={b["port"]: [b["min_ns"], b["max_ns"]] for b in budgets},
                unconstrained=sorted(pending))


def verify_hardware(work, command):
    """Feed only inputs, compare all 530 samples to the earlier independent Pair oracle."""
    snapshot, = (p for p in pairs() if p.name == "base")
    (work / "vectors.jsonl").write_text(vectors_text(snapshot.case, checks=False))
    reference = None
    for board in (None, BOARD, SKEWED):
        options = []
        if board is not None:
            (work / "Pair.xumt").write_text(board)
            options.extend(["--timing", "Pair.xumt"])
        artifacts = {t: success(invoke(work, command, *options, "--emit", t))
                     for t in ("ir", "sv", "v")}
        check_hierarchy(json.loads(artifacts["ir"])["definitions"], hierarchy(8))
        for t in ("sv", "v"):
            if "module Pair(" not in artifacts[t]:
                raise ValueError(f"missing Pair in {t}")
        trace = success(invoke(work, command, *options, "--sim", "vectors.jsonl"))
        verify_trace(snapshot.case, trace, checks=False)
        artifacts["sim"] = trace
        if reference is None:
            reference = artifacts
        for key, text in artifacts.items():
            if text != reference[key]:
                raise ValueError(f"board changed {key}")
    return dict(unchanged=list(reference), samples=len(snapshot.case.vectors), variants=3)


def exercise(work, binary, case):
    files = {"Pair.xum": case.top, "Lane.xum": case.lane, "Counter.xum": case.leaf}
    constraints = {"Pair.xumt": case.board} if case.board else {}
    constraints.update(case.extras)
    for filename, text in (files | constraints).items():
        (work / filename).write_text(text)
    command = [binary, "Pair.xum", "--lib", "Lane.xum", "--lib", "Counter.xum"]
    if case.width != 8:
        command.extend(["-P", f"W={case.width}"])
    options = board_args(constraints)
    result = invoke(work, command, *options, *TIMING)
    if len(constraints) > 1:
        reverse = invoke(work, command, *board_args(reversed(constraints)), *TIMING)
        for attr in ("returncode", "stdout", "stderr"):
            equal(getattr(reverse, attr), getattr(result, attr), f"file order {attr}")
    if case.code:
        verify_error(case, result)
        if case.name in ("wide_conflict", "min_exceeds_max"):
            for mode in (("--emit", "ir"), ("--emit", "sv"), ("--emit", "v"),
                         ("--emit", "signature"), ("--sim", "-"), ("--events", "-")):
                verify_error(case, invoke(work, command, *options, *mode))
        return dict(diagnostic=case.code)
    stats = verify_report(case, success(result))
    if case.name == "board":
        stats.update(verify_hardware(work, command))
    return stats


def accept(binary: Path):
    jobs = [*CASES, None]
    rows = [dict(case=c.name if c else "session", status="not_run") for c in jobs]
    report = dict(executable=str(binary), status="not_run", results=rows)
    try:
        if fingerprint() != DIGEST:
            raise ValueError("7b inventory or reference drift")
        report["sha256"] = sha256(binary.read_bytes()).hexdigest()
        report["version"] = subprocess.check_output([binary, "--version"], timeout=10,
                                                     text=True, env={"PATH": ""}).strip()
        for row, case in zip(rows, jobs, strict=True):
            try:
                if case is None:
                    row.update(session.verify(binary), status="ok")
                else:
                    with TemporaryDirectory() as tmp:
                        row.update(exercise(Path(tmp), binary, case), status="ok")
            except subprocess.TimeoutExpired as exc:
                row.update(status="timeout", error=str(exc))
            except OSError as exc:
                row.update(status="tool_error", error=str(exc))
            except (AssertionError, ValueError, TypeError, KeyError) as exc:
                row.update(status="mismatch", error=str(exc))
        if report["sha256"] != sha256(binary.read_bytes()).hexdigest():
            raise ValueError("compiler changed during acceptance")
        report["status"] = "ok" if all(r["status"] == "ok" for r in rows) else "failed"
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        report.update(status="tool_error", error=str(exc))
    return report
