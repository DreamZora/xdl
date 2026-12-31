"""Check the actual CLI, including the independent circuits and source locations."""
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from ..stage6a.oracle import _unique_object
from ..stage6b import runner as events
from .cases import BOARDS, CASES, PLAIN

# Fixture source, stimuli and independent expectations frozen in fd5c8f8642b4.
DIGEST = "310c5763ea3c2524f799658004da5f3dce693694f98897b9640983ae84df7b8b"
TIMING = ("--emit", "timing")


def inventory():
    data = json.dumps([BOARDS, *map(asdict, CASES)], sort_keys=True).encode()
    # The frozen inventory includes the original source filenames.
    if sha256(data.replace(b".xum", b".xdl")).hexdigest() != DIGEST:
        raise ValueError("changed timing fixtures or reference expectations")
    return CASES


def equal(actual, expected, label):
    # Python's boolean equals the integer 0 or 1. Check JSON types too.
    if json.dumps(actual, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError(f"{label}: expected {expected!r}, got {actual!r}")


def verify_report(case, text):
    report = json.loads(text, object_pairs_hook=_unique_object)
    bridge = case.name == "independent"
    fields = dict(format="xumi-timing-v1", module="LevelBridge" if bridge else "Blink",
                  parameters={} if bridge else dict(CLK_HZ=case.clk_hz, BLINK_HZ=1),
                  level="L0", sta="not_run", exceptions=[], clock_relations="unverified",
                  unconstrained_clocks=[] if case.sources else ["clk"])
    for key, value in fields.items():
        equal(report[key], value, key)
    ports = ("clk_src", "clk_dst") if bridge else (("clk",) if case.sources else ())
    clocks = report["clocks"]
    equal(sorted(clk["port"] for clk in clocks), sorted(ports), "clock inputs")
    for clock in clocks:
        name = clock["port"]
        equal([clock[key] for key in ("period_ns", "rise_ns", "fall_ns", "frequency_hz")],
              case.waveform, name)
        expected = (case.sources[ports.index(name)],) if bridge else case.sources
        sources = [(s["kind"], s["file"], s["line"], s["column"]) for s in clock["sources"]]
        equal(sorted(sources), sorted(expected), f"{name} declarations")
    equal([r["port"] for r in report["requirements"]], ["clk"] if case.boards else [],
          "frequency checks")
    return ports


def verify_error(case, result):
    if (result.returncode != 1 or result.stdout or
            not re.search(rf"\b{case.code}:", result.stderr) or
            not all(re.search(rf"(?<!\w){re.escape(token)}(?!\w)" if not token.endswith(":")
                              else re.escape(token), result.stderr) for token in case.details)):
        raise ValueError(f"expected {case.code} {case.details}, got exit {result.returncode} "
                         f"{result.stderr[:500]} stdout={result.stdout[:80]!r}")


def success(result):
    if result.returncode or result.stderr or not result.stdout.strip():
        raise ValueError(f"exit {result.returncode}: {result.stderr[:500]}")
    return result.stdout


def hardware(text):
    # Moving a hardware line to insert a constraint may change source spans.
    def drop_spans(pairs):
        row = _unique_object(pairs)
        row.pop("at", None)
        return row
    graph = json.loads(text, object_pairs_hook=drop_spans)
    equal(graph["module"], "Blink", "IR module")
    equal(graph["domains"]["default"]["clock"], "clk", "IR clock")
    equal(graph["signals"]["count"]["width"], 25, "counter width")
    return graph


def unchanged(work, binary, case):
    """Compare the original and triply constrained sources in the same location."""
    observed = []
    for source, options in ((PLAIN, ()), (case.source, board_args(case.boards))):
        (work / "input.xum").write_text(source)

        def emit(target, *flags):
            return success(events.invoke(work, binary, [*options, "--emit", target, *flags]))

        outputs = {"ir": hardware(emit("ir"))}
        for target in ("sv", "v"):
            outputs[target] = emit(target, "--no-source-comments")
            if "module Blink(" not in outputs[target] or "// xumi:" in outputs[target]:
                raise ValueError(f"missing Blink or unexpected source comments in {target}")
        observed.append(outputs)
        # 50 MHz / (2 * 12.5 MHz) = 2. Keep the board clock unchanged.
        inputs = "".join(json.dumps({"inputs": {"rst": i}}) + "\n" for i in (1, 0, 0, 1))
        args = [*options, "-P", "BLINK_HZ=12500000", "--sim", "-"]
        text = success(events.invoke(work, binary, args, inputs))
        expected = [dict(sample=i, before=None if old is None else dict(led=old), after=dict(led=q))
                    for i, (old, q) in enumerate(((None, 0), (0, 0), (0, 1), (1, 0)), 1)]
        expected.append(dict(checked=0, engine="interpreter", samples=4, status="ok"))
        equal([json.loads(s, object_pairs_hook=_unique_object) for s in text.splitlines()],
              expected, "Blink short trace")
    for key in observed[0]:
        equal(observed[1][key], observed[0][key], f"unchanged {key}")


def board_args(boards):
    return [arg for path in boards for arg in ("--timing", path)]


def exercise(work, binary, case):
    (work / "input.xum").write_text(case.source)
    for name in case.boards:
        if name in BOARDS:
            (work / name).write_text(BOARDS[name])
    options = board_args(case.boards)
    if case.clk_hz != 50_000_000:
        options.extend(["-P", f"CLK_HZ={case.clk_hz}"])
    result = events.invoke(work, binary, [*options, *TIMING])
    if case.code:
        verify_error(case, result)
        if case.name == "file_conflict":
            args = [*board_args(reversed(case.boards)), *TIMING]
            other = events.invoke(work, binary, args)
            verify_error(case, other)
            equal(other.stderr, result.stderr, "load order")
        if case.name == "board_mismatch":
            for mode in (("--emit", "ir"), ("--emit", "sv"), ("--emit", "v"),
                         ("--sim", "-"), ("--events", "-")):
                verify_error(case, events.invoke(work, binary, [*options, *mode]))
        return dict(diagnostic=case.code)
    ports = verify_report(case, success(result))
    if case.name == "merged":
        unchanged(work, binary, case)
        return dict(ports=ports, unchanged=["ir", "sv", "v", "sim"])
    if case.name == "independent":
        bridge, = (c for c in events.CASES if c.name == "level")
        proc = events.invoke(work, binary, ["--events", "-"], events.vectors(bridge, False))
        events.verify_sim(bridge, proc, False, False)
        return dict(ports=ports, events=len(bridge.events))
    return dict(ports=ports)


def accept(binary):
    cases = inventory()
    rows = [dict(case=case.name, status="not_run") for case in cases]
    report = dict(executable=str(binary), results=rows)
    try:
        report["sha256"] = sha256(binary.read_bytes()).hexdigest()
        report["version"] = subprocess.run([binary, "--version"], env={"PATH": ""},
                                           capture_output=True, text=True, timeout=10,
                                           check=True).stdout.strip()
        for row, case in zip(rows, cases, strict=True):
            try:
                with TemporaryDirectory() as tmp:
                    row.update(exercise(Path(tmp), binary, case), status="ok")
            except subprocess.TimeoutExpired as e:
                row.update(status="timeout", error=str(e))
            except OSError as e:
                row.update(status="tool_error", error=str(e))
            except (ValueError, KeyError, TypeError) as e:
                row.update(status="mismatch", error=str(e))
        if report["sha256"] != sha256(binary.read_bytes()).hexdigest():
            raise ValueError("compiler changed during acceptance")
        report["status"] = "ok" if all(row["status"] == "ok" for row in rows) else "failed"
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        report.update(status="tool_error", error=str(e))
    return report
