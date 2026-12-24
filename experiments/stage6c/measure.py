"""Paired Blink CLI latency with one board file, a control repeat and a bad board."""

import argparse
import csv
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from random import Random
from select import select
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..stage5.oracle import Case
from ..stage6a.oracle import vectors_text, verify_trace
from .cases import BOARDS, BOARD50, BOARD100, PLAIN, CASES
from .runner import inventory, verify_error, verify_report

MODES = {"base": (), "repeat": (), "board": ("--timing", BOARD50),
         "conflict": ("--timing", BOARD100)}
SV = ("--emit", "sv")
BOARD, = (c for c in CASES if c.name == "board")
CONFLICT, = (c for c in CASES if c.name == "board_mismatch")


def invoke(binary, work, mode, args):
    command = [binary, "input.xdl", *MODES[mode], *args]
    # Normal samples include process exit and capture. Stop the diagnostic clock
    # at the first complete line, then still require a clean failure with no RTL.
    start = perf_counter_ns()
    with subprocess.Popen(command, cwd=work, env={"PATH": ""}, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            prefix = b""
            if mode == "conflict":
                while b"\n" not in prefix:
                    if len(prefix) > 65536 or not select([proc.stderr], [], [], 15)[0]:
                        raise ValueError("missing complete first diagnostic")
                    block = proc.stderr.read1(4096)
                    if not block:
                        raise ValueError("expected a diagnostic on stderr")
                    prefix += block
                end = perf_counter_ns()
            out, err = proc.communicate(timeout=15)
            if mode != "conflict":
                end = perf_counter_ns()
        finally:
            if proc.poll() is None:
                proc.kill()
    if mode == "conflict":
        check_conflict(proc.returncode, out, prefix + err)
    elif proc.returncode or err or not out:
        raise ValueError(f"{command}: exit {proc.returncode}, stderr={err!r}")
    return out, (end - start) / 1e6


def check_conflict(code, out, err):
    line = err.partition(b"\n")[0].decode()
    if not line.startswith("board100.xdlt:3:5: E_TIMING_CONFLICT:"):
        raise ValueError(f"unexpected first diagnostic: {line}")
    verify_error(CONFLICT, subprocess.CompletedProcess([], code, out.decode(), line))


def preflight(binary, work):
    """The board must be bound. It must not affect either graph or behavior."""
    inventory()
    verify_report(BOARD, invoke(binary, work, "board", ("--emit", "timing"))[0])
    for blink, leds in [(1, "00000000"), (12_500_000, "00110010")]:
        # Keep CLK_HZ at 50 MHz. Only change BLINK_HZ to observe toggles and reset.
        params = () if blink == 1 else ("-P", f"BLINK_HZ={blink}")
        case = Case(work / "input.xdl", "Blink", {"BLINK_HZ": blink},
                    tuple((dict(rst=int(r)), dict(led=int(y)))
                          for r, y in zip("10000001", leds, strict=True)))
        (work / "test.jsonl").write_text(vectors_text(case))
        for args in [("--emit", "ir"), SV, ("--sim", "test.jsonl")]:
            base, board = (invoke(binary, work, mode, params + args)[0] for mode in ("base", "board"))
            if board != base:
                raise ValueError(f"board changed {params} {args}")
            if args == ("--emit", "ir"):
                ir = json.loads(base)
                if (ir["module"] != "Blink" or
                        ir["parameters"] != dict(CLK_HZ=50_000_000, BLINK_HZ=blink)):
                    raise ValueError("unexpected Blink hardware graph")
            elif args == SV:
                if b"module Blink(" not in base or b"endmodule" not in base:
                    raise ValueError("missing Blink RTL")
                if not params:
                    reference = base
            else:
                verify_trace(case, base.decode())
    return reference


def measure(binary, rounds):
    rng = Random(42)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "input.xdl").write_text(PLAIN)
        for name, text in BOARDS.items():
            (work / name).write_text(text)
        reference = preflight(binary, work)
        for i in range(1, rounds + 1):
            order = rng.sample(tuple(MODES), len(MODES))
            times = {}
            for mode in order:
                out, times[mode] = invoke(binary, work, mode, SV)
                if mode != "conflict" and out != reference:
                    raise ValueError(f"round {i} {mode}: unexpected RTL change")
            yield dict(round=i, order=" ".join(order), **{k + "_ms": times[k] for k in MODES})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--rounds", type=int, default=101)
    cli.add_argument("--csv", type=Path, required=True)
    args = cli.parse_args()
    if args.rounds < 1:
        cli.error("rounds must be positive")
    binary = args.compiler.resolve(strict=True)
    digest = sha256(binary.read_bytes()).hexdigest()
    rows = list(measure(binary, args.rounds))
    if sha256(binary.read_bytes()).hexdigest() != digest:
        raise ValueError("compiler changed during measurement")
    with args.csv.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(binary, digest, len(rows), "rounds")
    for mode in MODES:
        values = sorted(row[mode + "_ms"] for row in rows)
        p95 = values[ceil(len(values) * .95) - 1]
        print(f"{mode}: P50 {median(values):.6f} ms P95 {p95:.6f} ms")
    noise = median(abs(r["base_ms"] - r["repeat_ms"]) for r in rows)
    delta = median(r["board_ms"] - r["base_ms"] for r in rows)
    print(f"median |repeat-base| {noise:.6f} ms, median board-base {delta:.6f} ms")


if __name__ == "__main__":
    main()
