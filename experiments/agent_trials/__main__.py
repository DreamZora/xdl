"""Replay the three fixed model tasks on the selected backend with independent vectors."""

import argparse
import json
from pathlib import Path
import re
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.holdout import submitted
from experiments.syntax.check import simulate
from experiments.syntax.frontend import compile_source
from experiments.syntax.outputs import INTERMEDIATE
from experiments.syntax.verify_rtl import ToolFailure, write_dut
from .cases import HERE, TASKS, WIDTHS, contract, vectors


def execute(work, design, inputs, target):
    if target == "native":
        from experiments.syntax.native import Native, cycle_events

        model = Native(design)
        model.check(model.prepare(cycle_events(design, inputs)))
    elif target in INTERMEDIATE:
        from experiments.syntax.check_lowering import netlist

        netlist(work, design.name, design.rtl(target=target), target)
        simulate(work, design, inputs)
    else:
        write_dut(work, design.rtl(target=target), target)
        simulate(work, design, inputs, target=target)


def grade(task, source, target):
    if source is None:
        return dict(status="not_run", compiled=False, tool_ms=0)
    start = perf_counter_ns()
    compiled = False
    w = None
    samples = 0

    def result(status, detail=""):
        return dict(status=status, compiled=compiled, width=w, passed_samples=samples,
                    detail=detail, tool_ms=round((perf_counter_ns() - start) / 1e6, 3))

    try:
        if len(source.splitlines()) > 32:
            return result("budget", "source exceeds 32 lines")
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            designs = {}
            for w in WIDTHS:
                try:
                    design = compile_source(source, {} if w == 8 else {"W": w})
                except ValueError as err:
                    return result("compile", str(err))
                if (design.params != {"W": w} or design.variant != "next" or
                        (design.name, design.inputs, design.outputs) != contract(task, w)):
                    return result("interface", "module, parameters, syntax or pins differ")
                domains = list(design.domains.values())
                if design.latch or len(domains) != int(task != "diagnostic") or any(
                    (d.clock, d.edge, d.reset, d.active_high, d.async_sync)
                    != ("clk", "rising", "rst", True, False) for d in domains
                ):
                    return result("interface", "clock or reset differs")
                designs[w] = design
            compiled = True
            for w, design in designs.items():
                inputs = list(vectors(task, w))
                execute(work, design, inputs, target)
                samples += len(inputs)
    except TimeoutExpired as err:
        return result("timeout", str(err))
    except ToolFailure as err:
        mismatch = re.search(r"FATAL: tb\.sv:\d+: (sample \d+: [^\n]+)", str(err))
        if err.tool == "vvp" and err.code == 1 and mismatch:
            return result("behavior", mismatch[1])
        return result("tool_error", str(err))
    except AssertionError as err:
        if target == "native" and re.match(r"event [0-9]+: .* expected=", str(err)):
            return result("behavior", str(err))
        return result("tool_error", str(err))
    except ValueError as err:
        return result("unsupported" if "E_TARGET" in str(err) else "tool_error", str(err))
    except (OSError, RuntimeError) as err:
        return result("tool_error", str(err))
    return result("passed")


def replay(folder, target):
    if folder.resolve() == (HERE / "answers").resolve():
        folder = submitted(folder)
    rows = {}
    for task in TASKS:
        def attempt(number):
            file = folder / f"{task}.{number}.xum"
            source = file.read_text() if file.is_file() else None
            return grade(task, source, target)

        initial = attempt(1)
        rows[task] = [initial]
        if initial["status"] in ("compile", "interface", "behavior", "budget"):
            rows[task].append(attempt(2))
    first = [attempts[0] for attempts in rows.values()]
    return dict(target=target, total=len(TASKS), compiled=sum(r["compiled"] for r in first),
                first_pass=sum(r["status"] == "passed" for r in first),
                final_pass=sum(a[-1]["status"] == "passed" for a in rows.values()), tasks=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--answers", type=Path, default=HERE / "answers")
    parser.add_argument("--prompt", choices=TASKS, help="print the exact task instead of grading")
    parser.add_argument("--target", choices=("sv", "v", *INTERMEDIATE, "native"), default="sv")
    options = parser.parse_args()
    if options.prompt:
        print((HERE / "briefing.txt").read_text() + (HERE / f"{options.prompt}.txt").read_text(), end="")
        return
    report = replay(options.answers, options.target)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["final_pass"] != report["total"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
