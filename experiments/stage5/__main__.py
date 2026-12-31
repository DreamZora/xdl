"""Validate the selected external Xumi compiler without falling back to the reference."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

from ..syntax.verify_rtl import ROOT, ToolFailure
from .oracle import load_cases
from .runner import Compiler, FAULTS, changed_case, check_domain, diagnostic, edit, exercise, trace_check


def version(*args):
    result = subprocess.run(args, cwd=ROOT, text=True, capture_output=True, timeout=10, check=True)
    return (result.stdout or result.stderr).strip().splitlines()[0]


def run(compiler, cases, targets, only):
    rows = []

    def record(name, fn, **context):
        row = dict(test=name, status="not_run", **context)
        rows.append(row)
        try:
            row.update(fn())
            row["status"] = "ok"
        except (OSError, RuntimeError, ValueError, KeyError, ToolFailure,
                subprocess.TimeoutExpired, TypeError, IndexError) as exc:
            status = "mismatch"
            if isinstance(exc, subprocess.TimeoutExpired):
                status = "timeout"
            elif "E_TARGET" in str(exc):
                status = "unsupported"
            elif isinstance(exc, OSError) or (isinstance(exc, ToolFailure) and "sample " not in str(exc)):
                status = "tool_error"
            row.update(status=status, error=str(exc))
            print(row, file=sys.stderr)

    inventory = list(dict.fromkeys(c.top for c in cases))
    if set(inventory) != set(FAULTS):
        raise ValueError("fault coverage must match the independent inventory")
    tops = [only] if only else inventory
    for target in targets:
        for top in tops:
            if top == "LevelBridge":
                continue
            group = [c for c in cases if c.top == top]
            for case in group:
                record("vectors", lambda: exercise(compiler, case, target)[0],
                       source=str(case.source.relative_to(ROOT)), top=top, params=case.params,
                       target=target, vectors=len(case.vectors))

            default = next(c for c in group if not c.params)
            extra, text = changed_case(default)
            record("edit", lambda: exercise(compiler, extra, target, source=text)[0],
                   top=top, target=target)
            record("trace", lambda: trace_check(compiler, default, target), top=top, target=target)
            params, before, after, diff = FAULTS[top]
            broken = next(c for c in group if c.params == params)
            text = edit(broken.source.read_text(), before, after)
            record("fault", lambda: exercise(compiler, broken, target, source=text, fault=diff)[0],
                   top=top, params=params, target=target)

    if "Adder" in tops:
        source = next(c.source for c in cases if c.top == "Adder").read_text()
        record("E_PARAM", lambda: diagnostic(compiler, source, {"W": 0}, "E_PARAM", ["1:14", "W", "0"]))
    if "Blink" in tops:
        source = next(c.source for c in cases if c.top == "Blink").read_text()
        record("E_DIV", lambda: diagnostic(compiler, source, {"CLK_HZ": 13, "BLINK_HZ": 2},
                                         "E_DIV", ["4:25", "13", "4"]))
        missing = edit(source, "next count = tick ? 0 : count +% 1", "")
        record("E_MISSING", lambda: diagnostic(compiler, missing, {}, "E_MISSING", ["14:5", "count"]))
    if only in (None, "LevelBridge"):
        record("domains", lambda: check_domain(compiler))
    expected = {(t, c.top, tuple(sorted(c.params.items())), len(c.vectors))
                for c in cases if only is None or c.top == only for t in targets}
    actual = [(r["target"], r["top"], tuple(sorted(r["params"].items())), r["vectors"])
              for r in rows if r["test"] == "vectors"]
    if not rows or len(actual) != len(expected) or set(actual) != expected:
        raise ValueError("inconsistent executed configuration list")
    return rows


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--reference", action="store_true", help="explicit Python reference run")
    mode.add_argument("--compiler", type=Path, help="path to the candidate executable")
    cli.add_argument("--only", choices=[*FAULTS, "LevelBridge"], help="partial acceptance")
    cli.add_argument("--target", choices=["sv", "v"], help="partial acceptance")
    cli.add_argument("--json", type=Path, help="write per-test evidence")
    args = cli.parse_args()
    compiler = Compiler((Path(sys.executable) if args.reference else args.compiler).resolve(), args.reference)
    targets = [args.target] if args.target else ["sv", "v"]
    report = dict(mode="reference" if args.reference else "candidate",
                  partial=bool(args.only or args.target), executable=str(compiler.executable),
                  command=sys.argv, status="not_run", results=[])
    try:
        report.update(sha256=sha256(compiler.executable.read_bytes()).hexdigest(),
                      compiler_version=version(str(compiler.executable), "--version"),
                      revision=version("git", "rev-parse", "HEAD"),
                      iverilog=version("iverilog", "-V"), vvp=version("vvp", "-V"),
                      yosys=version("yosys", "-V"))
        rows = run(compiler, load_cases(), targets, args.only)
        report["results"] = rows
        if sha256(compiler.executable.read_bytes()).hexdigest() != report["sha256"]:
            raise ValueError("executable changed while running")
        report["status"] = "ok" if all(r["status"] == "ok" for r in rows) else "failed"
    except (OSError, ValueError, IndexError, subprocess.SubprocessError) as exc:
        report.update(status="tool_error", error=str(exc))
        print(exc, file=sys.stderr)
    for target in targets:
        passed = [r for r in report["results"] if r.get("target") == target
                  and r["test"] == "vectors" and r["status"] == "ok"]
        print(target, len(passed), "passed configurations,", sum(r["vectors"] for r in passed),
              "vectors,", sum(r["seeded"] for r in passed), "seeded boundaries")
    print(report["mode"], "partial" if report["partial"] else "full", report["status"],
          len(report["results"]), "checks")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")
    return int(report["status"] != "ok")


if __name__ == "__main__":
    sys.exit(main())
