"""Exercise coefficient ownership, delayed forwarding and array scale."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess

from experiments.stage78lang import require, word
from experiments.stage78lang.replay import call
from experiments.stage92.delay import Case
from experiments.stage143memory.hardware import hardware

from .oracle import CASES, output, rows, trace

HERE = Path(__file__).resolve().parent
FILES = ("correlator.xdl", "bank.xdl", "mac.xdl")


def compile_args(compiler, n, d, span):
    return [compiler, FILES[0], "--lib", FILES[1], "--lib", FILES[2],
            "-P", f"N={n}", "-P", f"D={d}", "-P", f"S={span}"]


def circuit(name, n, d, span):
    inputs = dict(clk=1, rst=1, take=1, load=1, lane=(n - 1).bit_length(),
                  addr=(d - 1).bit_length(), weight=8, sample=4)
    outputs = dict(total=12, valid=1)
    sequence = []
    for frame in rows(n, d, span):
        for clk, phase in enumerate(("before", "expect")):
            expected = {k: word(frame[phase][k], w) if phase in frame else "x" * w
                        for k, w in outputs.items()}
            sequence.append((dict(clk=clk, **frame["inputs"]), expected))
    return Case(name, "correlator", (HERE / FILES[0]).read_text(), inputs, outputs,
                dict(N=n, D=d, S=span), sequence, {})


def inspect(root, cmd, n, d, span):
    ir = json.loads(call(root, *cmd, "--emit", "ir"))["definitions"]
    key = f"bank$D${d}"
    require(set(ir) == {"correlator", key, "mac"}, tuple(ir))
    banks = ir["correlator"]["instances"]
    require(len(banks) == n and all(row["definition"] == key for row in banks.values()), n)
    require(ir[key]["instances"]["compute"]["definition"] == "mac", key)
    mem = ir[key]["memories"]["coeff"]
    require((mem["width"], mem["depth"], mem["read"]["mode"]) == (8, d, "read_old"), mem)
    state = sum(v["width"] for name in ("mac", key)
                for v in ir[name]["signals"].values() if v["role"] == "register")
    require(state == 18 + (d - 1).bit_length(), state)
    return dict(shape=[n, d, span], definitions=len(ir), children=n * 2, ram_bits=n * d * 8,
                register_bits=state * n, read_register_bits=n * 8)


def replay(root, cmd, vectors, jit):
    report = {}
    for engine in ("interpreter", "orc") if jit else ("interpreter",):
        result = call(root, *cmd, "--sim", vectors, "--engine", engine)
        actual = [json.loads(line) for line in result.splitlines()]
        frames = [json.loads(line) for line in vectors.read_text().splitlines()]
        require(actual.pop() == dict(status="ok", checked=len(frames), samples=len(frames),
                                     engine=engine), (engine, cmd))
        for i, (row, ref) in enumerate(zip(actual, frames, strict=True), 1):
            require(row == dict(sample=i, before=ref.get("before"), after=ref["expect"]),
                    (engine, i, row, ref))
        report[engine] = len(actual)
    return report


def inspect_products(root, cmd, n, d, span):
    # A reset can erase a wrong contribution before a lane is selected again.
    probes = [output(k, pin) for k in range(n) for pin in ("total", "valid")]
    keys = [output(k, "valid") for k in range(n)]
    args = [s for name in probes for s in ("--probe", name)]
    frames = list(rows(n, d, span, instrumented=True))
    path = root / "probes.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in frames))
    result = call(root, *cmd, *args, "--sim", path).splitlines()
    summary = json.loads(result.pop())
    require(summary == dict(status="ok", engine="interpreter", samples=len(frames),
                            checked=len(frames)), summary)
    count = 0
    for i, (line, ref) in enumerate(zip(result, frames, strict=True), 1):
        observed = json.loads(line)
        require(observed.get("before") == ref.get("before")
                and observed["after"] == ref["expect"], i)
        count += sum(observed["after"][k] for k in keys)
    return count


def edits(root, compiler, name, n, d, span):
    request = dict(version=1, top=FILES[0], libs=FILES[1:], params=dict(N=n, D=d, S=span),
                   sim=str(HERE / (name + ".jsonl")), emit=["ir", "v", "sv", "rtlil", "gates"])
    # At the first contribution, sample=15 must use coefficient 199, not the
    # just-stored zero, and the next sample is already waiting for that zero.
    faults = [
        (FILES[2], "+%", "-%", (-15 * 199) % 4096),
        (FILES[1], "read_old", "read_new", 0),
        (FILES[0], "let value[i] = sample",
         "if i == 0 { let value[i] = sample ^ 1 } else { let value[i] = sample }", 14 * 199),
    ]
    messages = [request]
    for filename, old, changed, _ in faults:
        path = root / filename
        text = path.read_text()
        require(text.count(old) == 1, old)
        messages.extend([request | {"overlays": {str(path): text.replace(old, changed)}}, request])
    result = subprocess.run([compiler, "--session-v1"], cwd=root, capture_output=True,
                            input="".join(json.dumps(m) + "\n" for m in messages),
                            text=True, timeout=120)
    require(result.returncode == 1, result.stderr)
    good, *answers = map(json.loads, result.stdout.splitlines())
    require(good["ok"] and len(answers) == 2 * len(faults), name)
    index = n * d + 3
    for i, (filename, _, _, actual) in enumerate(faults):
        failed, restored = answers[2*i:2*i+2]
        diagnostic = failed["diagnostic"]
        event = diagnostic["event"]
        require(not failed["ok"] and diagnostic["code"] == "E_MISMATCH"
                and all(event[k] == v for k, v in dict(index=index, phase="after",
                        signal="total", expected=2985, actual=actual).items()), diagnostic)
        require(failed["trace"] == good["trace"][:index-1], filename)
        require(restored["ok"] and restored["trace"] == good["trace"]
                and restored["artifacts"] == good["artifacts"], filename)
    return index


def scale(root, compiler):
    # Stress the simulation path with all 500 banks active. Near the binding
    # boundary only check admissibility and recovery; no full-array claim.
    shape = (500, 2, 7)
    cmd = compile_args(compiler, *shape)
    vectors = root / "scale.jsonl"
    vectors.write_text(trace(*shape))
    report = inspect(root, cmd, *shape)
    report["cycles"] = replay(root, cmd, vectors, False)
    print("scale", report, flush=True)
    launch = next(rows(*shape))
    for n in (9362, 9363, 9362):
        cmd = compile_args(compiler, n, 2, 7)
        result = subprocess.run([*cmd, "--sim", "-"], cwd=root,
                                input=json.dumps(launch) + "\n",
                                text=True, capture_output=True, timeout=120)
        if n == 9363:
            require(result.returncode == 1 and not result.stdout
                    and "E_LIMIT" in result.stderr and "65536 bindings" in result.stderr,
                    result.stderr)
            print(n, result.stderr.strip())
        else:
            require(result.returncode == 0 and json.loads(result.stdout.splitlines()[-1]) ==
                    dict(status="ok", engine="interpreter", samples=1, checked=1), result.stderr)
            print(n, "reset checked")


def verify(compiler, jit, with_hardware, with_scale):
    with TemporaryDirectory() as path:
        root = Path(path)
        for source in FILES:
            (root / source).write_text((HERE / source).read_text())
        for name, shape in CASES.items():
            cmd = compile_args(compiler, *shape)
            vectors = HERE / (name + ".jsonl")
            require(vectors.read_text() == trace(*shape), f"stale input: {vectors}")
            report = inspect(root, cmd, *shape)
            report["cycles"] = replay(root, cmd, vectors, jit)
            report["products"] = inspect_products(root, cmd, *shape)
            report["first_fault"] = edits(root, compiler, name, *shape)
            if with_hardware:
                report["generic"] = hardware(root, cmd, circuit(name, *shape))
            print(name, report, flush=True)
        if with_scale:
            scale(root, compiler)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--jit", action="store_true", help="also select LLVM ORC")
    parser.add_argument("--hardware", action="store_true", help="include four Yosys and Icarus paths")
    parser.add_argument("--scale", action="store_true", help="run the 500-bank and binding-limit probes")
    args = parser.parse_args()
    verify(args.compiler.resolve(strict=True), args.jit, args.hardware, args.scale)
