"""Cold build and checked replay of one independent counter trace on Linux."""

import argparse
import json
import os
from pathlib import Path
from random import Random
import resource
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from .cases_seq import counter
from .frontend import compile_source
from .verify_rtl import ROOT, ToolFailure, run


ENGINES = ("python", "icarus", "native")
SEED = 42
WIDTH = 4
TRACE = list(counter(WIDTH))
CYCLES = len(TRACE)
SOURCE = ROOT / "examples/counter/next.xdl"


def interpreter(design):
    from .test_ir_vectors import read_all, settle

    domain, = design.domains.values()
    if domain.edge != "rising" or domain.async_sync or domain.reset != "rst":
        raise ValueError("benchmark requires a rising edge with synchronous reset")

    def prepare(trace):
        def replay(length, repeats):
            for _ in range(repeats):
                state = {}
                for i in range(length):
                    inputs, expected = trace[i]
                    if inputs[domain.reset] == domain.active_high:
                        state = read_all(design.initial, {})
                    else:
                        state = read_all(design.updates, settle(design, inputs, state))
                    value = read_all(design.drives, settle(design, inputs, state))["value"]
                    if value != expected["value"]:
                        raise AssertionError(f"sample {i+1}: value={value} expected={expected['value']}")

        return replay

    return prepare


def icarus(design, work):
    from .check import packed

    # Keep one copy of the trace in the simulator, as in the native replay.
    (work / "dut.sv").write_text(design.rtl())
    (work / "tb.sv").write_text(f"""
module tb;
    logic clk = 0, rst, clear, enable;
    wire [{WIDTH-1}:0] value;
    logic [{WIDTH-1}:0] expected;
    logic [{WIDTH+2}:0] samples [0:{CYCLES-1}];
    integer i, j, length, repeats, count = 0;
    Counter dut(.*);
    initial begin
        if (!$value$plusargs("length=%d", length) || !$value$plusargs("repeats=%d", repeats))
            $fatal(1, "missing replay limits");
        $readmemb("vectors.bin", samples);
        for (j = 0; j < repeats; j = j+1)
            for (i = 0; i < length; i = i+1) begin
                {{rst, clear, enable, expected}} = samples[i]; #1;
                clk = 1; #1;
                if (value !== expected)
                    $fatal(1, "sample %0d: value=%0d expected=%0d", i+1, value, expected);
                clk = 0; #1;
                count = count + 1;
            end
        $display("PASS %0d", count);
        $finish;
    end
endmodule
""")
    run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", "dut.sv", "tb.sv")

    def prepare(trace):
        ports = {"rst": 1, "clear": 1, "enable": 1}
        rows = [packed(ports, pins) + packed({"value": WIDTH}, expected) for pins, expected in trace]
        (work / "vectors.bin").write_text("\n".join(rows) + "\n")

        def replay(length, repeats):
            output = run(work, "vvp", "sim", f"+length={length}", f"+repeats={repeats}")
            if f"PASS {length*repeats}" not in output.splitlines():
                raise RuntimeError("incomplete counter replay")

        return replay

    return prepare


def native(design):
    from .native import Native, cycle_events

    model = Native(design)

    def prepare(trace):
        batches = {n: model.prepare(cycle_events(design, trace[:n])) for n in (2, CYCLES)}

        def replay(length, repeats):
            model.check(batches[length], repeats=repeats)

        return replay

    return prepare


def fault_test(prepare, engine):
    pins, expected = TRACE[-1]
    actual = expected["value"]
    wrong = actual ^ 1
    replay = prepare([*TRACE[:-1], (pins, {"value": wrong})])
    site = f"event {CYCLES*3-1}" if engine == "native" else f"sample {CYCLES}"
    try:
        replay(CYCLES, 1)
    except (ToolFailure, AssertionError) as exc:
        if isinstance(exc, ToolFailure) and (exc.tool != "vvp" or exc.code != 1):
            raise
        if f"{site}: value={actual} expected={wrong}" not in str(exc):
            raise
    else:
        raise AssertionError(f"{engine} missed a wrong final value")


def sample(engine, repeats, started):
    if CYCLES != 96 or not TRACE[0][0]["rst"] or TRACE[1][1]["value"] != 1:
        raise ValueError("expected the 96-cycle trace with reset followed by increment")
    with TemporaryDirectory() as tmp:
        t0 = perf_counter_ns()
        design = compile_source(SOURCE.read_text(), {"W": WIDTH})
        t1 = perf_counter_ns()
        if engine == "icarus":
            prepare = icarus(design, Path(tmp))
        else:
            prepare = interpreter(design) if engine == "python" else native(design)
        t2 = perf_counter_ns()
        replay = prepare(TRACE)
        t3 = perf_counter_ns()
        replay(2, 1)  # Check reset and first increment.
        t4 = perf_counter_ns()
        replay(CYCLES, 1)
        t5 = perf_counter_ns()
        replay(CYCLES, repeats)
        end = perf_counter_ns()
        peak = max(resource.getrusage(who).ru_maxrss for who in (
            resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN
        ))
        # A fault must be detected at the last sample, not merely any time.
        fault_test(prepare, engine)
        return {
            "frontend_ms": (t1 - t0) / 1e6, "build_ms": (t2 - t1) / 1e6,
            "pack_ms": (t3 - t2) / 1e6, "cold_setup_ms": (t3 - started) / 1e6,
            "cold_first_ms": (t4 - started) / 1e6,
            "short_ms": (t5 - t4) / 1e6, "long_ms": (end - t5) / 1e6,
            "cycles_per_s": 1e9 * CYCLES * repeats / (end - t5), "peak_KiB": peak,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--repeats", type=int, default=1024)
    parser.add_argument("--json", action="store_true", help="include all samples")
    parser.add_argument("--worker", choices=ENGINES, help=argparse.SUPPRESS)
    parser.add_argument("--start", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("requires Linux for process RSS and shared monotonic clock")
    if args.rounds < 1 or not 1 <= args.repeats <= (2**31 - 1) // CYCLES:
        parser.error("positive rounds and a positive 32-bit cycle count required")
    if args.worker and not args.start:
        parser.error("missing start time")
    if args.worker:
        print(json.dumps(sample(args.worker, args.repeats, args.start)))
        return

    rng = Random(SEED)
    samples = {engine: [] for engine in ENGINES}
    for _ in range(args.rounds):
        for engine in rng.sample(ENGINES, len(ENGINES)):
            cmd = [sys.executable, "-m", "experiments.syntax.measure_native", "--worker", engine,
                   "--repeats", str(args.repeats), "--start", str(perf_counter_ns())]
            result = subprocess.run(cmd, check=True, cwd=ROOT, stdout=subprocess.PIPE, timeout=120)
            samples[engine].append(json.loads(result.stdout))
    summary = {name: {key: median(r[key] for r in rows) for key in rows[0]}
               for name, rows in samples.items()}
    if args.json:
        versions = {}
        for tool, flag in (("clang", "--version"), ("iverilog", "-V"), ("vvp", "-V")):
            versions[tool] = run(ROOT, tool, flag).splitlines()[0]
        print(json.dumps({
            "rounds": args.rounds, "seed": SEED, "cycles": CYCLES * args.repeats,
            "cpu_affinity": sorted(os.sched_getaffinity(0)), "python": sys.version,
            "tools": versions, "samples": samples, "median": summary,
        }, indent=2))
    else:
        print(f"Counter W={WIDTH}, {args.rounds} rounds, {CYCLES*args.repeats} checked cycles, medians")
        print("engine", *summary[ENGINES[0]])
        for name, row in summary.items():
            print(name, *(f"{v:.4f}" for v in row.values()))


if __name__ == "__main__":
    main()
