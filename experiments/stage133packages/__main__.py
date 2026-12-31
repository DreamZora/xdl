"""Run the real native package host offline; Python stays outside the namespace."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage133bind.sandbox import isolate
from xumi_tools.extensions import resolve


def run(prefix, *args, error=None):
    result = subprocess.run([*prefix, "/xumi", *args], capture_output=True, text=True, timeout=30)
    if error:
        if result.returncode != 1 or result.stdout or error not in result.stderr:
            raise ValueError((args, result))
        return
    if result.returncode or result.stderr:
        raise ValueError((args, result))
    return json.loads(result.stdout)


def check(args, work):
    example = Path(__file__).parent
    for name in ["mask.xum", "expected.jsonl"]:
        shutil.copy(example / name, work)
    recipe = shutil.copytree(example / "recipe", work / "recipe")
    basic = [*isolate(args.xumi, work), "--proc", "/proc", "--dev", "/dev"]
    # Compare the historical writer's data-only lock to a fresh native lock.
    legacy = shutil.copytree("extensions/ice40/register", work / "legacy")
    original = resolve([legacy], base=work).lock()
    old_lock = work / "old.lock"
    old_lock.write_text(json.dumps(original, sort_keys=True, indent=2) + "\n")
    if run(basic, "extensions", "--extension", "legacy", "--locked", "old.lock") != original:
        raise ValueError("legacy lock changed")

    pkg = ["extensions", "--extension", "recipe"]
    lock = run(basic, *pkg, "--write-lock", "recipe.lock")
    if lock["format"] != "xumi-extensions-v2" or lock != run(
            basic, "--extension", "recipe", "--extension-lock", "recipe.lock", "--emit", "extension-lock"):
        raise ValueError("task and compiler locks differ")
    pkg.extend(["--locked", "recipe.lock"])
    base = ["--trust", "--input", "source=mask.xum"]
    logic = [*pkg, "--run", "lab.mask:check", *base, "--input", "trace=expected.jsonl",
             "-P", "M=1", "--out", "logic"]
    run(basic, *pkg, "--run", "lab.mask:check", error="E_TRUST")
    run(basic, *logic)
    if (work / "logic/result.jsonl").read_bytes() != (work / "expected.jsonl").read_bytes():
        raise ValueError("wrong interpreter trace")

    physical = [*pkg, "--run", "lab.mask:rtl", *base, "--out", "physical",
                "--tool", "iverilog=/usr/bin/iverilog", "--tool", "vvp=/usr/bin/vvp"]
    run(basic, *physical, error="E_TOOL")
    with_eda = isolate(args.xumi, work, iverilog=args.iverilog, vvp=args.vvp)
    truth = recipe / "truth.txt"
    expected = truth.read_bytes()
    truth.write_bytes(expected + b"\n")
    run(with_eda, *physical, error="E_LOCK")
    truth.write_bytes(expected)
    source = work / "mask.xum"
    text = source.read_text()
    source.write_text(text.replace("x ^ M", "x | M"))
    run(with_eda, *physical, error="line 2")
    out = work / "physical"
    if out.exists():
        raise ValueError("failed task left a partial output")
    source.write_text(text)
    report = run(with_eda, *physical)
    if (report != json.loads((out / "task.json").read_text())
            or [step["tool"] for step in report["steps"]] != ["xumi", "iverilog", "vvp"]
            or (out / "trace.txt").read_bytes() != expected
            or (out / "design.v").read_bytes() != (work / "logic/design.v").read_bytes()):
        raise ValueError("physical task differs from the original design and truth table")
    print("v1 lock matches; v2 lock shared; Xumi 3 -> 2; Icarus 4/4 after line 2 failure and recovery")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ["xumi", "iverilog", "vvp"]:
        parser.add_argument(name, type=Path)
    with TemporaryDirectory() as tmp:
        check(parser.parse_args(), Path(tmp))
