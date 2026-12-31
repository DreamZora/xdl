"""Check variable-length transfers without reconstructing the register chain."""
import argparse
import json
from pathlib import Path
import subprocess

from experiments.stage78lang import require, word
from experiments.stage92.delay import Case
from experiments.stage143memory.hardware import hardware
from .oracle import CONFIGS, encode, oracle

HERE = Path(__file__).resolve().parent


def command(compiler, width, depth):
    return [compiler, "framed.xum", "--lib", "buffer.xum", "--lib", "byte_stuff.xum",
            "-P", f"L={depth}", "-P", f"W={width}"]


def sim(cmd, engine, rows):
    run = subprocess.run([*cmd, "--engine", engine, "--sim", "-"], cwd=HERE, capture_output=True,
                         input=encode(rows), text=True, timeout=120, check=True)
    trace = [json.loads(line) for line in run.stdout.splitlines()]
    require(trace.pop() == dict(checked=len(rows), engine=engine, status="ok", samples=len(rows)), cmd)
    for i, (step, row) in enumerate(zip(trace, rows, strict=True), 1):
        require(step == dict(sample=i, before=row.get("before"), after=row["expect"]), (i, step, row))


def replay(cmd, name, width, depth, rows):
    inputs = dict(clk=1, rst=1, offered=1, data=width, tail=1, dst_ready=1)
    outputs = dict(ready=1, dst_payload=width+1, dst_valid=1)
    edges = []
    for row in rows:
        for clk, phase in enumerate(("before", "expect")):
            observed = {key: word(row[phase][key], size) if phase in row else "x"*size
                        for key, size in outputs.items()}
            edges.append((dict(clk=clk, **row["inputs"]), observed))
    case = Case(name, "framed", (HERE/"framed.xum").read_text(), inputs, outputs,
                dict(W=width, L=depth), edges, {})
    return hardware(HERE, cmd, case)


def scale(exe):
    # One more three-field connection than there are pipeline stages.
    for depth in (21845, 21844):
        run = subprocess.run([*command(exe, 4, depth), "--emit", "signature"],
                             cwd=HERE, capture_output=True, text=True, timeout=120)
        if depth == 21845:
            require(run.returncode == 1 and "E_LIMIT: connect expansion exceeds 65536 fields"
                    in run.stderr and not run.stdout, run.stderr)
            print(depth, run.stderr.strip())
        else:
            require(run.returncode == 0 and json.loads(run.stdout)["parameters"]["L"] == depth,
                    run.stderr)
            print(depth, "signature checked")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--jit", action="store_true")
    parser.add_argument("--hardware", action="store_true")
    parser.add_argument("--scale", action="store_true")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    for name, (width, depth) in CONFIGS.items():
        rows, counts = oracle(width, depth)
        require(encode(rows) == (HERE/f"{name}.jsonl").read_text(), "stale stream fixture")
        cmd = command(exe, width, depth)
        for engine in ("interpreter", "orc") if args.jit else ("interpreter",):
            sim(cmd, engine, rows)
        print(name, len(rows), counts, flush=True)
        if args.hardware:
            print(replay(cmd, name, width, depth, rows), flush=True)
    if args.scale:
        scale(exe)
