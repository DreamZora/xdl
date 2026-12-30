"""Check wide arithmetic in isolated CLI and V1 sessions, optionally replay four exports."""
import argparse
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from experiments.stage78lang import require
from experiments.stage141events.__main__ import sandbox
from experiments.stage141hold.__main__ import compare, encode, run, trace

from . import arithmetic, product
from .hardware import hardware

HERE = Path(__file__).resolve().parent


def cases():
    yield "Adder", dict(W=128), arithmetic.carry()
    for w in arithmetic.WIDTHS:
        pins = arithmetic.lane(w)
        if w == 512:
            sample = list(map(json.loads, (HERE / "sample.jsonl").read_text().splitlines()))
            require(sample == pins[2][2:4], "sample trace changed")
        yield "lane", dict(W=w), pins
    for pins in product.cases():
        yield "product", dict(A=pins[0]["a"], B=pins[0]["b"]), pins


def check(work, cmd, source, params, engine, mode, outputs, rows):
    req = dict(version=1, top=source, params=params, engine=engine)
    pin = next(iter(outputs))
    bit = 1 << (outputs[pin] - 1)
    index = min(37, len(rows))
    row = rows[index - 1]
    good = row["expect"][pin]
    flipped = row | {"expect": row["expect"] | {pin: good ^ bit}}
    # Force an error after crossing a batch boundary and before a malformed suffix.
    (work / "bad").write_text(encode(rows[:index - 1] + [flipped]) + "{\n")
    request = req | {mode: "valid"}
    requests = [request, req | {mode: "bad"}, request]
    first, failed, restored = run(work, [*cmd, "--session-v1"], encode(requests), 1)
    require(first["ok"] and restored["ok"] and not first["plan_reused"]
            and restored["plan_reused"], (source, params, mode, engine, first.get("diagnostic")))
    expected = trace(rows, mode, engine)
    compare(first["trace"], expected)
    compare(failed["trace"], expected[:index - 1])
    compare(restored["trace"], expected)
    diag = failed["diagnostic"]
    want = dict(index=index, kind="sample" if mode == "sim" else "event", phase="after",
                signal=pin, inputs=row["inputs"], expected=good ^ bit, actual=good)
    require(not failed["ok"] and diag["code"] == "E_MISMATCH" and diag["event"] == want, diag)


def verify(compiler, jit, exports, baseline):
    with TemporaryDirectory() as directory:
        work = Path(directory)
        cmd = sandbox(compiler, work)
        for top, params, (inputs, outputs, rows) in cases():
            source = top + ".xdl"
            path = HERE.parents[1] / "examples/adder/next.xdl" if top == "Adder" else HERE / source
            copyfile(path, work / source)
            (work / "valid").write_text(encode(rows))
            flags = [arg for name, value in params.items() for arg in ("-P", f"{name}={value}")]
            engines = ["interpreter", "orc"] if jit else ["interpreter"]
            report = dict(top=top, params=params, rows=len(rows), engines=engines)
            for mode in ("sim", "events"):
                if baseline:
                    rejected = run(work, [*cmd, source, *flags, "--" + mode, "valid",
                                          "--engine", "orc"], "", 1,
                                   "E_TARGET: LLVM ORC supports values up to 128 bits")
                    require(not rejected, (top, params, "unexpected successful prefix"))
                    report["old_orc"] = "E_TARGET"
                for engine in engines:
                    check(work, cmd, source, params, engine, mode, outputs, rows)
            if exports:
                if top == "product":
                    report["hardware"] = product.hardware(work, compiler, inputs, outputs, rows)
                else:
                    report["hardware"] = hardware(work, [compiler, source, *flags], top,
                                                  inputs, outputs, rows)
            print(json.dumps(report), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--jit", action="store_true", help="also check both ORC modes")
    mode.add_argument("--baseline", action="store_true", help="reproduce stage 142 ORC refusals")
    parser.add_argument("--hardware", action="store_true", help="include Yosys and Icarus")
    args = parser.parse_args()
    verify(args.compiler.resolve(strict=True), args.jit, args.hardware, args.baseline)
