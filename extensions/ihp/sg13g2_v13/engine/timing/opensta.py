"""Check the objects and effective constraints in OpenSTA 2.0.17 reports."""

from decimal import Decimal
from pathlib import Path
import re

from .common import check_times, fs, identity, require
from .sg13g2 import LIBRARY_PREFIX


def program(top, constraints, pairs, inputs):
    pins = " ".join(f"{{{a}}} {{{b}}}" for a, b in pairs)
    body = (f"set top {top}\nset clock {constraints.clock}\nset pairs {{{pins}}}\n"
            + Path(__file__).with_name("check.tcl").read_text())
    token = identity([inputs, body])
    return token, f'set identity {token}\nputs "BEGIN $identity"\n'+body


def observation(text, start, end, mode, constraints, *, archived=False):
    """Cross-check per-path polarity, effective I/O delays and signed slack."""
    where = f"{start} -> {end} {mode}"
    require(text.startswith(f"OBSERVED {start} {end}\n"), "E_COVERAGE", where)
    for title, pin in (("Startpoint", start), ("Endpoint", end)):
        require(re.findall(rf"^{title}: (\S+)", text, re.M) == [pin.split("/")[0]],
                "E_COVERAGE", f"{where}: wrong {title}")
    name = constraints.clock
    period, rise, _ = map(fs, constraints.waveform)
    edges = re.findall(rf"^\s*(-?[\d.]+)\s+-?[\d.]+\s+clock {name} \(rise edge\)$", text, re.M)
    require(f"Path Group: {name}\nPath Type: {mode}\n" in text and text.count("clock network delay (ideal)") == 2
            and list(map(fs, edges)) == [rise, rise if mode == "min" else rise+period],
            "E_EDGE", f"{where}: wrong {name} edge, group or mode")
    for direction, pin, sign in (("input", start, 1), ("output", end, -1)):
        pattern = rf"^\s*(-?[\d.]+)\s+-?[\d.]+(?:\s+[v^])?\s+{direction} external delay$"
        actual = list(map(fs, re.findall(pattern, text, re.M)))
        expected = [sign*fs(constraints.delays[pin][1][mode])] if "/" not in pin else []
        require(actual == expected, "E_DELAY", f"{where}: expected {expected} fs {direction}, got {actual}")
    rendered = []
    for label in ("arrival", "required"):
        fields = re.findall(rf"^\s*(-?[\d.]+)\s+data {label} time$", text, re.M)
        values = list(map(fs, fields))
        require(len(values) == 2 and values[1] == (-values[0] if label == "arrival" else values[0]),
                "E_REPORT", f"{where}: inconsistent {label}")
        rendered.append(fields[0])
    arrival, required = map(fs, rendered)
    slacks = re.findall(r"^\s*(-?[\d.]+)\s+slack \((\w+)\)$", text, re.M)
    require(len(slacks) == 1, "E_REPORT", f"{where}: missing or duplicate slack")
    value, flag = slacks[0]
    if archived and "PATH_SECONDS" not in text:
        # Frozen stage 30c logs only contain rounded nanoseconds.
        computed = required-arrival if mode == "max" else arrival-required
        require(abs(fs(value)-computed) <= 2 and flag == ("VIOLATED" if fs(value) < 0 else "MET"),
                "E_REPORT", f"{where}: inconsistent slack {value} {flag}")
    else:
        check_times(text, (*rendered, value), mode, flag, where, code="E_REPORT")
    return dict(start=start, end=end, mode=mode, arrival_fs=arrival, required_fs=required, slack_ns=value)


def parse(log, token, corner, constraints, registers, pairs):
    require(log.startswith(f"BEGIN {token}\n") and log.endswith(f"DONE {token}\n"),
            "E_STALE_REPORT", f"{corner}: old or truncated STA report")
    require("Error:" not in log and "Warning:" not in log, "E_STA", log[:800])
    header, *blocks = re.split("^CHECK ", log.removesuffix(f"DONE {token}\n"), flags=re.M)
    name = constraints.clock
    for label, expected in (("LIB", [LIBRARY_PREFIX+corner]), ("REG", registers),
                            ("RISE", registers), ("PORT", [name, *constraints.delays])):
        actual = re.findall(rf"^{label} (\S+)$", header, re.M)
        require(sorted(actual) == sorted(expected), "E_COVERAGE",
                f"{corner}: {label} inventory differs from mapping, got {actual[:6]}")
    clocks = re.findall(r"^CLOCK (\S+) ([\d.]+)$", header, re.M)
    waves = re.findall(rf"^{name}\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)$", header, re.M)
    wave = list(map(Decimal, constraints.waveform))
    require([(c, Decimal(p)) for c, p in clocks] == [(name, wave[0])]
            and [list(map(Decimal, w)) for w in waves] == [wave],
            "E_CLOCK", f"{corner}: expected {name} {wave}, observed {clocks} {waves}")
    require(len(blocks) == len(pairs)*2, "E_COVERAGE",
            f"{corner}: expected {len(pairs)*2} checks, got {len(blocks)}")
    checks = []
    for i, block in enumerate(blocks):
        a, b = pairs[i//2]
        mode = ("min", "max")[i%2]
        request, _, path = block.partition("\n")
        require(request == f"{a} {b} {mode}" and path != "MISSING\n",
                "E_COVERAGE", f"{corner}: missing or wrong {a} -> {b} {mode}")
        checks.append(observation(path, a, b, mode, constraints))
    summary = {}
    for kind in ("min", "max"):
        rows = [item for item in checks if item["mode"] == kind]
        worst = min(rows, key=lambda row: Decimal(row["slack_ns"]))
        summary[kind] = dict(worst=worst, violations=sum(Decimal(row["slack_ns"]) < 0 for row in rows))
    return dict(token=token, expected=len(pairs)*2, observed=len(checks), checks=checks, **summary)
