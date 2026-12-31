"""Reproduce the full tiny-tpu, its four components, and five faulty designs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage6a.oracle import _check
from ...stage7a.runner import invoke, success
from ...syntax.verify_rtl import ROOT, run
from ..__main__ import digest
from ..oracle import SEED, trace
from ..replay import interpret, run_hardware
from . import test_array, test_buffers, test_controller
from .faults import RESULTS, mutate, predictions
from .hardware import PORTS, TOP, structure
from .mapping import check_map
from .oracle import vectors
from .project import EXAMPLES, project
from .upstream import run_upstream

PARTS = {"Array4": test_array.vectors, "Controller4": test_controller.vectors,
         "Input4": test_buffers.input_events, "Result4": test_buffers.result_events}


def inventory(rows):
    """Require exactly the stimulus accepted in N0, including interrupted tasks."""
    edges = [r["inputs"] for r in rows if r["inputs"]["clk"]]
    text = "".join(f"{s['rst_n']} {s['start']} {s['a_in']:032x} {s['b_in']:032x}\n" for s in edges)
    samples = list(trace())
    summary = dict(starts=sum(p["start"] for p in edges), edges=len(edges),
                   resets=sum(not p["rst_n"] for p in edges),
                   done=sum(r["expect"]["done"] for r in rows[1::2]),
                   completed=sum(bool(s.rst_n and s.cycle == 15) for s in samples))
    if (summary != dict(starts=55, edges=870, resets=3, done=54, completed=53)
            or len(rows) != 1740 or any(a["inputs"] != dict(b, clk=0)
                                        for a, b in zip(rows[::2], edges, strict=True))):
        raise ValueError("unexpected N0 workload")
    reference = json.loads((ROOT / "docs/measurements/tiny-tpu-n0.json").read_text())
    identity = sha256(text.encode()).hexdigest()
    if identity != reference["replay"]["stimulus_sha256"]:
        raise ValueError("N0 stimulus changed")
    return dict(**summary, seed=SEED, stimulus_sha256=identity)


def boundary(jit, rows):
    blink = EXAMPLES.parent / "blink"
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        demo = [jit, blink / "next.xdl", "-P", "CLK_HZ=18", "-P", "BLINK_HZ=3"]
        result = success(invoke(work, demo, "--sim", blink / "short.jsonl", "--engine", "orc"))
        _check(result.splitlines()[-1], dict(status="ok", samples=5, checked=5, engine="orc"),
               "positive synchronous control")
        command = project(work, jit)
        (work / "input").write_text("".join(json.dumps(row)+"\n" for row in rows[:34]))
        rejected = []
        for engine, flag in (("orc", "--events"), ("orc", "--sim"), ("interpreter", "--sim")):
            proc = invoke(work, command, flag, "input", "--engine", engine)
            if proc.returncode != 1 or proc.stdout or "E_TARGET:" not in proc.stderr:
                raise ValueError(f"{engine} {flag}: expected E_TARGET, got {proc.stderr}")
            rejected.append([engine, flag])
        return dict(compiler=digest(jit), rejected=rejected, blink_samples=5)


def replay(name, binary, clean):
    """Every task has a private copy, including the fault-free verification."""
    with TemporaryDirectory(prefix="xumi-n2-") as tmp:
        work = Path(tmp)
        command = project(work, binary)
        mode = name if name in RESULTS else None
        top = name if name in PARTS else TOP
        rows = clean
        report = {}
        if top in PARTS:
            command = [binary, top + ".xdl"]
            if top == "Array4":
                command += ["--lib", "Pe.xdl", "--lib", "Mul8.xdl"]
            rows = list(PARTS[top]())
        if mode:
            mutate(work, mode)
            rows, first = predictions(mode, clean)
            # First check the compiler diagnostic against the original expected
            # data. Then replay every event against the predicted fault effects.
            prefix = interpret(work, command, clean, first)
            report.update(first_difference=first, first_result=RESULTS[mode],
                          matched_prefix=prefix["matched"])
        report["interpreter"] = interpret(work, command, rows, None)
        hardware = run_hardware(work, command, top, rows, *PORTS[top],
                                partial(structure, mutation=mode))
        traces = {artifact[phase]["trace_sha256"] for artifact in hardware.values()
                  for phase in ("raw", "mapped")}
        if len(traces) != 1:
            raise ValueError(f"{name}: hardware traces differ")
        if name == TOP:
            report["mapping"] = check_map(work, command, hardware)
        report["events"] = len(rows)
        report["trace_sha256"] = traces.pop()
        # Retain the per-target digest and physical cost. The trace and event
        # count above apply to all eight hardware runs.
        for artifact in hardware.values():
            for phase in ("raw", "mapped"):
                stats = artifact[phase]
                if stats.pop("events") != len(rows):
                    raise ValueError(f"{name}: wrong observation count")
                del stats["trace_sha256"]
                if name != TOP:
                    del stats["by_module"]
        report["hardware"] = hardware
        return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--quick", action="store_true", help="one job on the interpreter only")
    mode.add_argument("--local", action="store_true", help="all Xumi paths without Verilator")
    mode.add_argument("--upstream", type=Path, help="also replay the pinned SystemVerilog project")
    cli.add_argument("--jobs", type=int, default=1, help="concurrent independent Xumi projects")
    cli.add_argument("--orc", type=Path, help="also check explicit engine rejection and control")
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    binary = args.compiler.resolve(strict=True)
    jit = args.orc.resolve(strict=True) if args.orc else None
    if args.jobs < 1 or (args.json and args.json.resolve() in (binary, jit)):
        cli.error("choose positive jobs and a separate report path")
    if args.quick and jit:
        cli.error("--quick runs the interpreter only")
    rows = list(vectors())
    report = dict(compiler=digest(binary), quick=args.quick)
    if args.quick:
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            report["interpreter"] = interpret(work, project(work, binary), rows[:34], None)
        print("TinyTpu: reset and first matrix, 34 interpreter events matched")
    else:
        report["workload"] = inventory(rows)
        report["tools"] = [run(ROOT, tool, flag).splitlines()[0] for tool, flag in
                           ((binary, "--version"), ("iverilog", "-V"), ("yosys", "-V"))]
        report["engine_boundary"] = boundary(jit, rows) if jit else None
        report["upstream"] = None
        if args.upstream:
            upstream = report["upstream"] = run_upstream(args.upstream, rows)
            if (upstream["events"] != len(rows) or upstream["upstream_sha256"]["LICENSE"]
                    != digest(EXAMPLES / "LICENSE.tiny-tpu")):
                raise ValueError("upstream coverage or license changed")
            print(upstream["verilator"], upstream["events"], "events matched")
        else:
            print("upstream comparison not run")
        report.update(cases={}, faults={})
        tasks = [TOP, *PARTS, *RESULTS]
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            runs = pool.map(partial(replay, binary=binary, clean=rows), tasks)
            for name, result in zip(tasks, runs, strict=True):
                section = "faults" if name in RESULTS else "cases"
                report[section][name] = result
                print(name, result["events"], "events on nine paths", result.get("first_result", ""))
    if digest(binary) != report["compiler"]:
        raise ValueError("compiler changed during replay")
    if args.json:
        args.json.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
