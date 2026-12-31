"""Replay frozen drafts through the original SV workflow or the Rust interpreter."""

import argparse
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...agent_trials.__main__ import execute
from ...syntax.dump_ir import module_ir
from ...syntax.frontend import compile_source
from ...syntax.ir import label
from ...syntax.verify_rtl import ToolFailure
from ..oracle import Case, vectors_text, verify_trace
from .cases import HERE, TASKS, WIDTHS, contract, prompt, starter, vectors

RETRY = {"budget", "compile", "interface", "behavior"}


def interface(task, width, ir):
    name, inputs, outputs = contract(task, width)
    pins = {k: (s["role"], s["type"]) for k, s in ir["signals"].items()
            if s["role"] in ("input", "output")}
    expected = {k: (role, label(t)) for role, ports in (("input", inputs), ("output", outputs))
                for k, t in ports.items()}
    if (ir["module"] != name or ir["variant"] != "next" or ir["parameters"] != {"W": width}
            or pins != expected or ir["latch"] or len(ir["domains"]) != int("clk" in inputs)):
        return False
    for domain in ir["domains"].values():
        reset = domain["reset"]
        if not reset or (domain["clock"], domain["edge"], reset["signal"], reset["active_high"],
                         reset["mode"]) != ("clk", "rising", "rst", True, "sync"):
            return False
    return True


def invoke(compiler, work, width, *args, stdin=None):
    params = [] if width == 8 else ["-P", f"W={width}"]
    return subprocess.run([str(compiler.resolve()), "input.xum", *params, *args], cwd=work,
                          input=stdin, env={"PATH": ""}, capture_output=True, text=True, timeout=15)


def grade(task, source, flow, compiler=None):
    start = perf_counter_ns()
    compiled, width, samples = False, None, 0

    def result(status, detail=""):
        return dict(status=status, compiled=compiled, width=width, passed_samples=samples,
                    detail=detail, tool_ms=round((perf_counter_ns() - start) / 1e6, 3))

    if source is None:
        return result("not_run")
    if len(source.splitlines()) > 32:
        return result("budget", "source exceeds 32 lines")
    try:
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            path = work / "input.xum"
            path.write_text(source)
            designs = {}
            for width in WIDTHS:
                if flow == "rtl":
                    try:
                        design = compile_source(source, {} if width == 8 else {"W": width})
                    except ValueError as exc:
                        return result("compile", str(exc))
                    designs[width] = design
                    ir = module_ir(design, path.name)
                else:
                    p = invoke(compiler, work, width, "--emit", "ir")
                    if p.returncode or p.stderr:
                        diagnostic = re.match(r"input\.xum:\d+:\d+: E_\w+:", p.stderr)
                        status = "compile" if p.returncode == 1 and diagnostic else "tool_error"
                        return result(status, p.stderr.strip())
                    ir = json.loads(p.stdout)
                if not interface(task, width, ir):
                    return result("interface", "module, parameters, pins, clock or reset differ")
            compiled = True
            for width in WIDTHS:
                stimuli = tuple(vectors(task, width))
                if flow == "rtl":
                    execute(work, designs[width], stimuli, "sv")
                else:
                    case = Case(path, contract(task, width)[0], {"W": width}, stimuli)
                    p = invoke(compiler, work, width, "--sim", "-", stdin=vectors_text(case))
                    if p.returncode or p.stderr:
                        mismatch = re.match(r"input\.xum:\d+:\d+: E_MISMATCH: sample \d+ ", p.stderr)
                        status = "behavior" if p.returncode == 1 and mismatch else "tool_error"
                        return result(status, p.stderr.strip())
                    verify_trace(case, p.stdout)
                samples += len(stimuli)
    except ToolFailure as exc:
        difference = re.search(r"FATAL: tb\.sv:\d+: (sample \d+: [^\n]+)", str(exc))
        if exc.tool == "vvp" and exc.code == 1 and difference:
            return result("behavior", difference[1])
        return result("tool_error", str(exc))
    except subprocess.TimeoutExpired as exc:
        return result("timeout", str(exc))
    except (OSError, RuntimeError, KeyError, TypeError, ValueError) as exc:
        return result("tool_error", str(exc))
    return result("passed")


def replay(folder, flow, compiler):
    rows = {}
    for task in TASKS:
        attempts = []
        for n in (1, 2):
            path = folder / f"{task}.{n}.xum"
            source = path.read_text() if path.is_file() else None
            attempts.append(grade(task, source, flow, compiler))
            if attempts[-1]["status"] not in RETRY:
                break
        rows[task] = attempts
    return dict(flow=flow, total=len(TASKS), compiled=sum(r[0]["compiled"] for r in rows.values()),
                first_pass=sum(r[0]["status"] == "passed" for r in rows.values()),
                final_pass=sum(r[-1]["status"] == "passed" for r in rows.values()), tasks=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--flow", choices=("rtl", "sim"), required=True)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--task", choices=TASKS)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prompt", action="store_true")
    mode.add_argument("--file", type=Path)
    mode.add_argument("--answers", type=Path, help="directory containing TASK.1.xum and TASK.2.xum")
    args = parser.parse_args()
    if bool(args.task) != bool(args.prompt or args.file):
        parser.error("use --task with either --prompt or --file")
    if args.prompt:
        text, feedback = starter(args.task), ""
        if text is not None:
            failure = grade(args.task, text, args.flow, args.compiler)
            expected = "compile" if args.task.startswith("diagnostic") else "behavior"
            if failure["width"] != 1 or failure["status"] != expected:
                parser.error(f"unexpected starter result {failure}")
            feedback = "W=1，" + failure["detail"]
        print(prompt(args.task, feedback), end="")
        return
    if args.file:
        text = args.file.read_text() if args.file.is_file() else None
        report = grade(args.task, text, args.flow, args.compiler)
        passed = report["status"] == "passed"
    else:
        report = replay(args.answers or HERE / "answers" / args.flow, args.flow, args.compiler)
        passed = report["final_pass"] == report["total"]
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
