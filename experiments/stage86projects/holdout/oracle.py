"""Sealed edge oracle. Only Python's standard library is required."""

import argparse
import json
from pathlib import Path
import subprocess
import sys


def stimulus():
    # reset, tick, requests (A=1 B=2), byte A, byte B, service mode
    yield 1, 1, 3, 0, 255, 1
    yield 0, 0, 3, 0x83, 0x42, 1
    for i in range(10):
        yield 0, 1, 3, 0, 255, 0
    yield 0, 0, 1, 1, 2, 0  # blocked on stop symbol
    yield 0, 1, 2, 0, 0x96, 1  # simultaneous completion and reload
    for i in range(11):
        yield 0, 1, 0, i, i + 1, 0
    yield 0, 1, 2, 1, 0x20, 0
    yield 0, 1, 0, 0, 0, 1
    yield 1, 1, 3, 0, 255, 1  # cancel partial frame
    # Consecutive frames with arbitration on every completion edge. Requests
    # change while blocked. Reset at the would-be retirement of the last frame.
    for frame in range(8):
        yield 0, 1, 3, 0x55, 0xaa, frame % 2
        for i in range(10):
            yield 0, 1, 1 + i % 2, i, 13, 1 - frame % 2
    yield 1, 1, 3, 1, 2, 0
    # All bytes from both sources, including ties and stalls during payload.
    for byte in range(256):
        for requests in (1, 2, 3):
            yield 0, 1, requests, byte, 255 - byte, byte % 2
            for position in range(11):
                if position == byte % 11:
                    yield 0, 0, 3, 255, 0, 1
                yield 0, 1, 0, 0, 255, (position + 1) % 2


def vectors(mode):
    pending = []
    owner = 0
    for rst, tick, requests, a, b, service in stimulus():
        inputs = dict(rst=rst, tick=tick, request_a=requests & 1, byte_a=a,
                      request_b=requests >> 1, byte_b=b)
        if mode != "modified":
            service = 0
        if mode != "initial":
            inputs["service"] = service

        loaded = retired = 0
        if rst:
            owner = 0
            pending.clear()
        else:
            if tick and pending:
                pending.pop(0)
                if not pending:
                    retired, owner = owner, 0
            if not pending and requests:
                order = (2, 1) if service else (1, 2)
                loaded = owner = next(s for s in order if requests & s)
                data = a if owner == 1 else b
                bits = [int(c) for c in reversed(f"{data:08b}")]
                odd = service and owner == 2
                pending = [0, *bits, (sum(bits) + odd) % 2, 1]
        yield dict(inputs=inputs, expect=dict(loaded=loaded, retired=retired,
                   owner=owner, line=pending[0] if pending else 1))


def encode(rows):
    return "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows)


def replay(compiler, project, rows):
    command = [compiler.resolve(), "SerialPort.xdl", "--lib", "arb/PickCommand.xdl",
               "--lib", "tx/SendCommand.xdl", "--library", "broker.priority=arb/policy/index.xdl",
               "--library", "symbols.frame=tx/format/index.xdl",
               "--library-root", "arb/lib", "--library-root", "tx/lib", "--sim", "-"]
    result = subprocess.run(command, cwd=project, text=True, input=encode(rows),
                            stdout=subprocess.PIPE, check=True, timeout=60)
    report = [json.loads(line) for line in result.stdout.splitlines()]
    if len(report) != len(rows) + 1:
        raise ValueError("unexpected trace length")
    before = None
    for sample, row in enumerate(rows, 1):
        want = dict(sample=sample, before=before, after=row["expect"])
        if report[sample - 1] != want:
            raise ValueError((sample, want, report[sample - 1]))
        before = row["expect"]
    if report[-1] != dict(checked=len(rows), samples=len(rows), engine="interpreter", status="ok"):
        raise ValueError(report[-1])
    print(report[-1])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["initial", "modified", "disabled"], default="initial")
    parser.add_argument("--project", type=Path, default=Path(__file__).parent / "project")
    parser.add_argument("--compiler", type=Path)
    parser.add_argument("--short", action="store_true")
    args = parser.parse_args()
    rows = list(vectors(args.mode))
    if args.short:
        rows = rows[:28]
    if args.compiler:
        replay(args.compiler, args.project, rows)
    else:
        sys.stdout.write(encode(rows))
