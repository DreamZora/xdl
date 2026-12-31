"""Measure cold and edited Xumi projects through independent generic netlist replay."""

import argparse
from itertools import product
import json
from pathlib import Path
from random import Random
import re
import resource
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from types import SimpleNamespace

from . import cases_blink, cases_flow, check, check_fifo
from .project import Project
from .verify_rtl import ROOT, ToolFailure, run


SEED = 42
READ = {"sv": "read_verilog -sv source.sv", "v": "read_verilog source.v",
        "rtlil": "read_rtlil source.il", "gates": "read_rtlil source.il"}
TOPS = ("Blink", "Adder", "Pair", "Fifo2", "Fifo")
MODES = ("cold", "edit")


def snapshot(top, edited):
    if top == "Pair":
        files = {path: (ROOT / "examples" / path).read_text() for path in (
            "hierarchy/Pair.xum", "hierarchy/Lane.xum", "counter/next.xum"
        )}
        if not edited:
            key = "hierarchy/Pair.xum"
            if files[key].count("run = en_a") != 1:
                raise ValueError("Pair edit no longer applies")
            files[key] = files[key].replace("run = en_a", "run = !en_a")
        return files, {"W": 8}
    path = "storage/fifo.xum" if top == "Fifo" else f"{top.lower()}/next.xum"
    params = {
        "Blink": cases_blink.parameters(9 if edited else 5),
        "Adder": {"W": 65 if edited else 33},
        "Fifo2": {"W": 17 if edited else 8},
        "Fifo": {"D": 16 if edited else 3, "W": 8},
    }
    return {path: (ROOT / "examples" / path).read_text()}, params[top]


def vectors(top):
    if top == "Blink":
        return list(cases_blink.trace(9))
    if top == "Adder":
        limit = 1 << 65
        values = (0, 1, 2**64 - 1, 2**64, limit - 1)
        rows = []
        for a, b, cin in product(values, values, (0, 1)):
            carry, low = divmod(a + b + cin, limit)
            rows.append((dict(a=a, b=b, cin=cin), dict(sum_out=low, carry=carry)))
        return rows
    if top == "Fifo2":
        return list(cases_flow.buffer(17, 2))
    if top == "Fifo":
        return list(check_fifo.vectors(8, 16))
    if top != "Pair":
        raise ValueError(top)
    rows, a, b = [], 0, 0
    for i in range(530):
        rst, x, y = int(i in (0, 526)), int(i % 3 != 0), int(i % 2 == 0)
        a = 0 if rst else (a + x) % 256
        b = 0 if rst else (b + y) % 65536
        rows.append((dict(rst=rst, en_a=x, en_b=y), dict(a=a, b=b)))
    return rows


def bench_ports(signature):
    """Adapt a public project signature to the single-clock vector testbench."""
    return SimpleNamespace(name=signature.name, latch=signature.latch,
                           domains=dict(signature.domains),
                           inputs={p.name: p.kind for p in signature.inputs},
                           outputs={p.name: p.kind for p in signature.outputs})


def durations(log):
    # A single Yosys process avoids charging process startup twice or timing
    # an intermediate dump and reload. Require exactly one ordered marker set.
    stamps = re.findall(r"^\[([0-9]+\.[0-9]+)\] XUMI_(READ|SYNTH|DONE)$", log, re.M)
    if [label for _, label in stamps] != ["READ", "SYNTH", "DONE"]:
        raise RuntimeError("missing or repeated Yosys timing markers")
    a, b, c = (round(float(stamp) * 1e6) for stamp, _ in stamps)
    if not a <= b <= c:
        raise RuntimeError("invalid Yosys timing intervals")
    return b - a, c - b


def sample(top, target, mode, start):
    project = Project()
    if mode == "edit":
        files, params = snapshot(top, False)
        project.build(files, top, params).rtl(target=target)
        start = perf_counter_ns()
    files, params = snapshot(top, True)
    build = project.build(files, top, params)
    ready = perf_counter_ns()
    output = build.rtl(target=target)
    emitted = perf_counter_ns()
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        path = work / READ[target].split()[-1]
        size = path.write_bytes(output.encode())
        log = run(work, "yosys", "-Q", "-T", "-t", "-p",
                  f"log XUMI_READ; {READ[target]}; log XUMI_SYNTH; hierarchy -check -top {top}; "
                  f"synth -top {top} -flatten -noabc; check -assert; log XUMI_DONE; "
                  "write_verilog -noattr dut.sv; write_json mapped.json")
        mapped = perf_counter_ns()
        trace = vectors(top)
        check.simulate(work, bench_ports(build.definitions[top]), trace)
        done = perf_counter_ns()
        peak = max(resource.getrusage(who).ru_maxrss for who in (
            resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN
        ))
        read, synth = durations(log)
        cells = json.loads((work / "mapped.json").read_text())["modules"][top]["cells"]
        kinds = [cell["type"] for cell in cells.values()]
        dffs = sum("DFF" in kind for kind in kinds)
        if not kinds or any(k.startswith("$mem") for k in kinds) or bool(dffs) != (top != "Adder"):
            raise AssertionError(f"unexpected mapped cell types {set(kinds)}")
    # Secondary checks are outside the measured interval.
    if mode == "edit":
        clean = Project().build(files, top, params)
        if output != clean.rtl(target=target) or build.ir() != clean.ir():
            raise AssertionError("incremental and cold builds differ")
    if len(build.rebuilt) != (5 if top == "Pair" and mode == "cold" else 1):
        raise AssertionError(f"unexpected rebuilt definitions {build.rebuilt}")
    return dict(status="ok", emit_us=(emitted-ready)/1e3, size_B=size,
                read_us=read, synth_ms=synth/1e3, replay_ms=(done-mapped)/1e6,
                total_ms=(done-start)/1e6, peak_KiB=peak,
                cells=len(kinds), dffs=dffs, samples=len(trace), rebuilt=len(build.rebuilt))


def worker(top, target, mode):
    command = [sys.executable, "-m", "experiments.syntax.measure_backends",
               "--worker", top, target, mode, str(perf_counter_ns())]
    try:
        raw = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired as exc:
        return dict(status="timeout", error=str(exc))
    if raw.returncode:
        return dict(status="failed", error=raw.stderr[-2000:])
    return json.loads(raw.stdout)


def summarize(rows):
    if not rows or any(r["status"] != "ok" for r in rows):
        raise ValueError("incomplete measurements")
    for key in ("cells", "dffs", "size_B", "samples", "rebuilt"):
        if len({row[key] for row in rows}) != 1:
            raise ValueError(f"non-reproducible {key}")
    return {key: median(r[key] for r in rows) for key in rows[0] if key != "status"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--targets", nargs="+", choices=READ, default=list(READ))
    parser.add_argument("--tops", nargs="+", choices=TOPS, default=TOPS)
    parser.add_argument("--json", action="store_true", help="include raw samples and order")
    parser.add_argument("--worker", nargs=4, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("Linux required for shared monotonic clock and peak RSS")
    if args.worker:
        top, target, mode, start = args.worker
        try:
            row = sample(top, target, mode, int(start))
        except ValueError as exc:
            row = dict(status="unsupported" if "E_TARGET" in str(exc) else "failed", error=str(exc))
        except ToolFailure as exc:
            status = "mismatch" if exc.tool == "vvp" and "FATAL:" in str(exc) else "tool_failure"
            row = dict(status=status, error=str(exc)[-2000:])
        except subprocess.TimeoutExpired as exc:
            row = dict(status="timeout", error=str(exc))
        print(json.dumps(row))
        return
    if args.rounds < 1 or any(len(set(seq)) != len(seq) for seq in (args.tops, args.targets)):
        parser.error("expected positive rounds and distinct workloads and targets")
    rng = Random(SEED)
    groups = list(product(args.tops, MODES))
    rows = {f"{top}/{mode}/{t}": [] for top, mode in groups for t in args.targets}
    order = []
    for _ in range(args.rounds):
        for top, mode in rng.sample(groups, len(groups)):
            for target in rng.sample(args.targets, len(args.targets)):
                key = f"{top}/{mode}/{target}"
                order.append(key)
                rows[key].append(worker(top, target, mode))
    results = {}
    for key, entries in rows.items():
        try:
            results[key] = summarize(entries)
        except ValueError as exc:
            first = next((r for r in entries if r["status"] != "ok"), {"error": str(exc)})
            print(key, first, file=sys.stderr)
    if args.json:
        print(json.dumps(dict(rounds=args.rounds, seed=SEED, order=order, samples=rows,
                              median=results), indent=2))
    elif results:
        print("workload/mode/target", *next(iter(results.values())))
        for key, values in results.items():
            print(key, *(f"{v:.3f}" for v in values.values()))
    if len(results) != len(rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
