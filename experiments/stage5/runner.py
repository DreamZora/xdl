"""Run each compiler invocation in a fresh directory, apart from the oracle."""

from dataclasses import dataclass, replace
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..syntax.verify_rtl import ROOT, ToolFailure
from .oracle import validate


@dataclass(frozen=True)
class Compiler:
    executable: Path
    reference: bool = False

    def invoke(self, work, source, params, target, *, comments=True, error=None):
        out = work / f"dut.{target}"
        if out.exists() or out.is_symlink():
            raise ValueError("stale output")
        src = work / "input.xum"
        src.write_text(source)
        cmd = [str(self.executable)]
        if self.reference:
            cmd.extend(["-m", "experiments.syntax"])
        cmd.extend([str(src), "--emit", target, "-o", str(out)])
        for name, value in params.items():
            cmd.extend(["-P", f"{name}={value}"])
        if not comments:
            cmd.append("--no-source-comments")
        start = perf_counter_ns()
        proc = subprocess.run(cmd, cwd=ROOT if self.reference else work,
                              env=None if self.reference else {"PATH": ""},
                              text=True, capture_output=True, timeout=15)
        elapsed = (perf_counter_ns() - start) / 1e6
        if error:
            if proc.returncode <= 0 or out.exists() or out.is_symlink():
                raise ValueError(f"expected {error} with no output, exit {proc.returncode}")
            if not re.search(r"input\.xum:\d+:\d+: " + error + r"\b", proc.stderr):
                raise ValueError(f"expected {error} with location, got {proc.stderr}")
            return proc.stderr.strip(), elapsed
        if proc.returncode:
            raise RuntimeError(f"compiler exit {proc.returncode}: {proc.stderr}")
        if not out.is_file() or out.is_symlink() or not (data := out.read_text()).strip():
            raise ValueError("missing or empty compiler output")
        return data, elapsed


def edit(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"expected one occurrence of {before!r}")
    return text.replace(before, after)


# Source-level faults must compile; a compiler failure is not a detected discrepancy.
FAULTS = {
    "Adder": ({"W": 65}, "a +& b", "(a +% b) +& 0", "19: carry=0 expected_carry=1"),
    "Blink": ({"CLK_HZ": 18, "BLINK_HZ": 3}, "HALF - 1\n", "HALF - 2\n",
              "5: led=1 expected_led=0"),
    "Fifo2": ({}, "!full | ready_out", "!full", "7: ready_in=0 before_ready_in=1"),
}


def exercise(compiler, case, target, *, source=None, fault=None, comments=True):
    source = case.source.read_text() if source is None else source
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        rtl, ms = compiler.invoke(work, source, case.params, target, comments=comments)
        if comments and not re.search(r"// xumi:[^\n]*input\.xum:\d+:\d+", rtl):
            raise ValueError("missing source filename and coordinates")
        if not comments and "// xumi:" in rtl:
            raise ValueError("source comments not disabled")
        stats = {"compile_ms": ms, "sha256": sha256(rtl.encode()).hexdigest()}
        try:
            stats.update(validate(work, case, target, fault=bool(fault)))
        except ToolFailure as exc:
            if not fault or exc.tool != "vvp" or f"sample {fault} inputs=" not in str(exc):
                raise
            stats["first_difference"] = fault
        else:
            if fault:
                raise ValueError(f"missed injected error: {fault}")
        return stats, rtl


def trace_check(compiler, case, target):
    def locations(rtl):
        found = re.findall(r"// xumi:(?:[^\n]*:)?(\d+):(\d+)", rtl)
        return [(int(line), int(column)) for line, column in found]

    def strip(rtl):
        return re.sub(r"[ \t]*// xumi:.*", "", rtl)

    stats, first = exercise(compiler, case, target)
    moved, second = exercise(compiler, case, target, source="// one\n// two\n" + case.source.read_text())
    plain, third = exercise(compiler, case, target, comments=False)
    if len(locations(first)) < 5 or [(l+2, c) for l, c in locations(first)] != locations(second):
        raise ValueError("source lines did not follow edit")
    if strip(first) != strip(second) or strip(first) != third:
        raise ValueError("non-comment RTL changed")
    for key in ("cells", "dffs"):
        if not stats[key] == moved[key] == plain[key]:
            raise ValueError(f"{key} changed after comment edit")
    return {"locations": len(locations(first))}


def check_domain(compiler):
    source = (ROOT / "examples/clocks/level.xum").read_text()
    with TemporaryDirectory() as tmp:
        data, _ = compiler.invoke(Path(tmp), source, {}, "ir")
    ir = json.loads(data)
    for name, edge, mode, high in (("src", "rising", "sync", True),
                                  ("dst", "falling", "async_sync", False)):
        domain = ir["domains"][name]
        reset = domain["reset"]
        if (domain["edge"], domain["clock"], reset["mode"], reset["active_high"],
            reset["release_stages"]) != (edge, "clk_" + name, mode, high, 0 if high else 2):
            raise ValueError(f"bad domain {domain}")
    if (ir["signals"]["held"]["domain"], ir["signals"]["sampled"]["domain"],
        ir["sync_level"]["sampled"]["source"]) != ("src", "dst", "held"):
        raise ValueError("invalid level synchronizer")
    bad = edit(source, "drive seen_out = sampled", "drive seen_out = held")
    return diagnostic(compiler, bad, {}, "E_CDC", ["17:26", "held", "src", "dst"])


def diagnostic(compiler, source, params, code, terms):
    with TemporaryDirectory() as tmp:
        error, _ = compiler.invoke(Path(tmp), source, params, "ir", error=code)
    location, *required = terms
    match = re.search(r"input\.xum:" + re.escape(location) + ": " + code + r": (.*)", error)
    if not match or any(not re.search(r"\b" + re.escape(term) + r"\b", match[1]) for term in required):
        raise ValueError(f"incomplete diagnostic: {error}")
    return {"diagnostic": code}


def changed_case(case):
    """Extra tests outside the inventory, keeping the public ports unchanged."""
    source = case.source.read_text()
    if case.top == "Adder":
        vectors = tuple((dict(a=a, b=b, cin=c),
                         dict(sum_out=(a+b+c) % 8, carry=(a+b+c)//8))
                        for a, b, c in product(range(8), range(8), range(2)))
        case = replace(case, params={"W": 3}, vectors=vectors)
        source = source.replace("wide", "extended").replace("total", "result")
    elif case.top == "Fifo2":
        lines = source.splitlines(keepends=True)
        i, j = [k for k, line in enumerate(lines) if "next occupied" in line or "next rear" in line]
        lines[i], lines[j] = lines[j], lines[i]
        source = "".join(lines)
    else:
        source = source.replace("tick", "enable_tick")
    return replace(case, top="Renamed"), edit(source, case.top, "Renamed")
