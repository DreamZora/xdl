"""End-to-end stream replay and observable source edits on three two-state paths."""

import argparse
import csv
from hashlib import sha256
from itertools import chain
import json
import os
from pathlib import Path
from random import Random
import signal
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

# Edits must change a checked result, otherwise a stale model would pass.
EDITS = {
    "Counter": ("drive value = count", "drive value = count +% 1"),
    "Adder": ("drive carry = bit_at", "drive carry = !bit_at"),
    "Fifo2": ("occupied ? front : 0", "occupied ? front : 1"),
}
ENGINES = ("interpreter", "orc", "rtl")


def cases():
    from ..stage6a.oracle import load_cases

    all_cases = load_cases()
    for top in EDITS:
        params = {"W": 65} if top == "Adder" else {}
        case, = (c for c in all_cases if c.top == top and c.params == params)
        yield case


def interface(case):
    if case.top == "Counter":
        return dict(rst=1, clear=1, enable=1), dict(value=4)
    from ..stage5.oracle import _interface

    design = _interface(case)
    design.inputs.pop("clk", None)
    return design.inputs, design.outputs


def encoded(row):
    return json.dumps(row, sort_keys=True, separators=(",", ":")).encode() + b"\n"


def completion(engine, n):
    # The parent checks every returned value independently.
    return encoded(dict(engine=engine, checked=0, samples=n, status="ok"))


def edited(top, outputs):
    if outputs is None:
        return None
    if top == "Counter":
        return dict(value=(outputs["value"] + 1) % 16)
    if top == "Adder":
        return dict(outputs, carry=1 - outputs["carry"])
    return outputs if outputs["valid_out"] else dict(outputs, data_out=1)


def stream(case, repeats, *, change=False):
    """Warm up two samples, then repeat whole traces without restarting the model."""
    from ..syntax.check import packed

    ports, _ = interface(case)
    jsonl, bits, expected = [], [], []
    previous, depth = None, 0
    for n, (inputs, after, *before) in enumerate(
            chain(case.vectors[:2], case.vectors * repeats), 1):
        old = None
        if "rst" in inputs and previous is not None:
            old = previous
            if before:
                # The first reset in a repeated Fifo2 trace sees the last queue
                # head but NEW ready_out, unlike the uninitialized first reset.
                ready = int(depth < 2 or inputs["ready_out"])
                old = dict(previous, ready_in=ready)
                if not inputs["rst"] and old != before[0]:
                    raise ValueError(f"Fifo2 reference disagreement at {n}")
        if before:
            if inputs["rst"]:
                depth = 0
            else:
                depth += (before[0]["ready_in"] * inputs["valid_in"]
                          - before[0]["valid_out"] * inputs["ready_out"])
        previous = after
        if change:
            old, after = edited(case.top, old), edited(case.top, after)
        expected.append(encoded(dict(sample=n, before=old, after=after)))
        jsonl.append(encoded(dict(inputs=inputs)))
        bits.append(packed(ports, inputs).encode() + b"\n")
    return {mode: (b"".join(data[:2]), b"".join(data[2:]))
            for mode, data in (("jsonl", jsonl), ("bits", bits))}, expected


def bench(case):
    """Icarus emits the same before/after records as --sim. X/Z never match."""
    ports, outputs = interface(case)
    clocked = "rst" in ports
    lines = ["module tb;", "integer n = 0;"]
    if clocked:
        lines.append("logic clk = 0;")
    for name, width in ports.items():
        lines.append(f"logic [{width-1}:0] {name};")
    for name, width in outputs.items():
        lines.extend([f"wire [{width-1}:0] {name};", f"logic [{width-1}:0] old_{name};"])
    signals = sorted(outputs)
    spec = "{" + ",".join(f'"{key}":%0d' for key in signals) + "}"

    def display(fmt, *args):
        return f'$display({json.dumps(fmt)}, {", ".join(args)});'

    start = '{"after":' + spec + ',"before":'
    end = ',"sample":%0d}'
    lines.extend([f"logic [{sum(ports.values())-1}:0] raw;", f"{case.top} dut(.*);", "initial begin",
                  """while ($fscanf(32'h80000000, "%b", raw) == 1) begin""",
                  f"{{{', '.join(ports)}}} = raw;",
                  "n = n + 1; #1;"])
    if clocked:
        lines.extend(f"old_{name} = {name};" for name in signals)
        lines.extend(["clk = 1; #1;", "if (n > 1)",
                      display(start + spec + end, *signals, *("old_" + k for k in signals), "n"),
                      "else"])
    lines.append(display(start + "null" + end, *signals, "n"))
    if clocked:
        lines.append("clk = 0; #1;")
    lines.extend(["if (n <= 2) $fflush();", "end",
                  display('{"checked":0,"engine":"rtl","samples":%0d,"status":"ok"}', "n"),
                  "end", "endmodule"])
    return "\n".join(lines) + "\n"


def jit_worker(path):
    from . import compile_ir

    with compile_ir(json.loads(Path(path).read_text())) as model:
        n = 0
        for n, line in enumerate(sys.stdin.buffer, 1):
            old, after = model.step(json.loads(line)["inputs"])
            sys.stdout.buffer.write(encoded(dict(sample=n, before=old, after=after)))
            if n <= 2:
                sys.stdout.buffer.flush()
        sys.stdout.buffer.write(completion("orc", n))


def compare(actual, expected, offset):
    if actual == b"".join(expected):
        return
    lines = actual.splitlines(keepends=True)
    for i, (got, want) in enumerate(zip(lines, expected)):
        if got != want:
            raise ValueError(f"sample {offset+i}: expected {want!r}, got {got!r}")
    index = offset + min(len(lines), len(expected))
    raise ValueError(f"sample {index}: expected {len(expected)} lines, got {len(lines)}")


def timed(binary, case, engine, work, prepared):
    """Start a new toolchain. Do not feed the long replay until warmup passes."""
    inputs, expected = prepared
    warm, replay = inputs["bits" if engine == "rtl" else "jsonl"]
    cmd = [binary, work / "input.xum"]
    for name, value in case.params.items():
        cmd.extend(["-P", f"{name}={value}"])
    rss = work / "rss"
    rss.write_text("")
    timer = ["/usr/bin/time", "-a", "-o", rss, "-f", "%M"]
    start = perf_counter_ns()
    if engine == "interpreter":
        run = [*cmd, "--sim", "-"]
    else:
        target = "sv" if engine == "rtl" else "ir"
        out = work / f"dut.{target}"
        subprocess.run([*timer, *cmd, "--emit", target, "-o", out], check=True, timeout=30)
        if engine == "rtl":
            subprocess.run([*timer, "iverilog", "-g2012", "-tnull", out], check=True, timeout=30)
            subprocess.run([*timer, "iverilog", "-g2012", "-s", "tb", "-o", work / "sim",
                            out, work / "tb.sv"], check=True, timeout=30)
            run = ["vvp", work / "sim"]
        else:
            run = [sys.executable, "-m", "experiments.orc.measure", "--worker", out]

    def expired(*_):
        raise TimeoutError(f"{engine} stream stalled")

    with subprocess.Popen([*timer, *run], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          start_new_session=True) as process:
        previous = signal.signal(signal.SIGALRM, expired)
        signal.alarm(60)
        try:
            process.stdin.write(warm)
            process.stdin.flush()
            compare(process.stdout.readline() + process.stdout.readline(), expected[:2], 1)
            first = perf_counter_ns()
            data, _ = process.communicate(replay)
            if process.returncode:
                raise RuntimeError(f"{engine} exited with {process.returncode}")
            compare(data, expected[2:] + [completion(engine, len(expected))], 3)
            finish = perf_counter_ns()
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
    return ((first - start) / 1e6, (finish - first) / 1e6,
            max(map(int, rss.read_text().splitlines())))


def measure(binary, rounds, repeats):
    from ..stage5.runner import edit

    rng = Random(42)
    for case in cases():
        original = case.source.read_text()
        changed = edit(original, *EDITS[case.top])
        short = stream(case, 0, change=True)
        for count in repeats:
            prepared = stream(case, count)
            for r in range(1, rounds + 1):
                for position, engine in enumerate(rng.sample(ENGINES, 3), 1):
                    with TemporaryDirectory() as tmp:
                        work = Path(tmp)
                        (work / "tb.sv").write_text(bench(case))
                        src = work / "input.xum"
                        src.write_text(original)
                        first, reuse, peak = timed(binary, case, engine, work, prepared)
                        src.write_text(changed)
                        edited_ms, _, edit_peak = timed(binary, case, engine, work, short)
                        yield dict(top=case.top, engine=engine, round=r, position=position,
                                   repeats=count, reuse_samples=count * len(case.vectors),
                                   cold_ms=first, reuse_ms=reuse, total_ms=round(first + reuse, 6),
                                   edit_ms=edited_ms, peak_kib=peak, edit_peak_kib=edit_peak)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--csv", required=True, type=Path)
    parser.add_argument("--rounds", type=int, default=7)
    parser.add_argument("--repeats", type=int, nargs="+", default=[1, 16, 256])
    args = parser.parse_args()
    if args.rounds < 1 or min(args.repeats) < 1 or args.repeats != sorted(set(args.repeats)):
        parser.error("use positive rounds and strictly increasing positive repeat counts")
    binary = args.compiler.resolve(strict=True)
    digest = sha256(binary.read_bytes()).hexdigest()
    print(binary, digest, flush=True)
    rows = list(measure(binary, args.rounds, args.repeats))
    if sha256(binary.read_bytes()).hexdigest() != digest:
        raise ValueError("compiler changed during measurement")
    with args.csv.open("w", newline="") as f:
        csv_out = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
        csv_out.writeheader()
        csv_out.writerows(rows)
    print("top engine repeats cold_ms reuse_ms total_ms edit_ms peak_kib")
    for top in EDITS:
        for engine in ENGINES:
            for n in args.repeats:
                group = [r for r in rows if (r["top"], r["engine"], r["repeats"]) == (top, engine, n)]
                print(top, engine, n, *[round(median(r[key] for r in group), 3)
                      for key in ("cold_ms", "reuse_ms", "total_ms", "edit_ms", "peak_kib")])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        jit_worker(sys.argv[2])
    else:
        main()
