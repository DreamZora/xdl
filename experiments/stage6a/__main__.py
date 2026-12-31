"""Check the Rust interpreter on pinned stimuli, including stage 5 fault controls."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from .oracle import (DRIVERS, FAULTS, ROOT, fault_source, load_cases, vectors_text,
                     verify_fault, verify_trace)


def invoke(binary, case, fault, *, checks=True):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "input.xum").write_text(fault_source(case) if fault else case.source.read_text())
        (work / "vectors.jsonl").write_text(vectors_text(case, checks=checks))
        command = [str(binary), "input.xum", "--sim", "vectors.jsonl"]
        for name, value in case.params.items():
            command.extend(["-P", f"{name}={value}"])
        return subprocess.run(command, cwd=work, env={"PATH": ""}, capture_output=True,
                              text=True, timeout=15)


def run(binary):
    cases = load_cases()
    if set(FAULTS) != set(DRIVERS):
        raise ValueError("fault coverage changed")
    jobs = [("common", c) for c in cases[:-1]] + [("wide", cases[-1])]
    for top, (params, *_) in FAULTS.items():
        case, = (c for c in cases if c.top == top and c.params == params)
        jobs.append(("fault", case))
    rows = [dict(test=test, top=c.top, params=c.params, source=str(c.source.relative_to(ROOT)),
                 status="not_run") for test, c in jobs]
    report = dict(executable=str(binary), status="not_run", results=rows)
    try:
        digest = sha256(binary.read_bytes()).hexdigest()
        report["sha256"] = digest
        report["version"] = subprocess.run([str(binary), "--version"], env={"PATH": ""},
                                           text=True, capture_output=True, check=True,
                                           timeout=10).stdout.strip()
        for row, (test, case) in zip(rows, jobs):
            try:
                if test == "fault":
                    result = invoke(binary, case, True)
                    row["first_difference"] = verify_fault(case, result)
                else:
                    # Check independently that the interpreter computes the outputs
                    # even if it receives no expectations at all.
                    for mode in ("inputs_only", "with_checks"):
                        row["mode"] = mode
                        checks = mode == "with_checks"
                        result = invoke(binary, case, False, checks=checks)
                        if result.returncode or result.stderr:
                            raise ValueError(f"exit {result.returncode}: {result.stderr.strip()}")
                        verify_trace(case, result.stdout, checks=checks)
                        row[mode] = "ok"
                    del row["mode"]
                    row["samples"] = len(case.vectors)
                row["status"] = "ok"
            except subprocess.TimeoutExpired as exc:
                row.update(status="timeout", error=str(exc))
            except OSError as exc:
                row.update(status="tool_error", error=str(exc))
            except ValueError as exc:
                status = "unsupported" if "E_TARGET" in str(exc) else "mismatch"
                row.update(status=status, error=str(exc))
        if digest != sha256(binary.read_bytes()).hexdigest():
            raise ValueError("compiler changed during acceptance")
        report["status"] = "ok" if all(r["status"] == "ok" for r in rows) else "failed"
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        report.update(status="tool_error", error=str(exc))
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    report = run(args.compiler.resolve())
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")
    if "error" in report:
        print(report["error"], file=sys.stderr)
    for row in report["results"]:
        if "error" in row:
            print(row, file=sys.stderr)
    for test in ("common", "wide", "fault"):
        rows = [r for r in report["results"] if r["test"] == test]
        passed = sum(r["status"] == "ok" for r in rows)
        samples = sum(r.get("samples", 0) for r in rows)
        print(f"{test}: {passed}/{len(rows)} passed", f"({samples} vectors)" if samples else "")
    return int(report["status"] != "ok")


if __name__ == "__main__":
    sys.exit(main())
