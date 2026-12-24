"""Exercise LLJIT from real Rust graph exports against the pinned 6a oracle."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from . import compile_ir
from ..stage5.runner import Compiler, FAULTS, edit
from ..stage6a.oracle import load_cases

FAULT_CASES = {
    "Counter": ({}, "count +% 1", "count +% 0", "2: value=0 expected_value=1"),
    "Adder": FAULTS["Adder"],
    "Fifo2": FAULTS["Fifo2"],
}


def first_difference(model, case):
    for i, (inputs, after, *old) in enumerate(case.vectors):
        before = None
        if i and "rst" in inputs:
            before = old[0] if old else case.vectors[i-1][1]
        actual_before, actual_after = model.step(inputs)
        for expected, result, phase in ((before, actual_before, "before"),
                                        (after, actual_after, "expected")):
            if expected is None and result is None:
                continue
            if expected is None or result is None or expected.keys() != result.keys():
                raise ValueError(f"sample {i+1} {phase}: expected {expected}, got {result}")
            for key, value in expected.items():
                if result[key] != value:
                    return f"{i+1}: {key}={result[key]} {phase}_{key}={value}"
    return None


def exercise(compiler, case, fault=False):
    source = case.source.read_text()
    expected = None
    if fault:
        _, old, new, expected = FAULT_CASES[case.top]
        source = edit(source, old, new)
    with TemporaryDirectory() as tmp:
        text, _ = compiler.invoke(Path(tmp), source, case.params, "ir")
    graph = json.loads(text)
    if graph["module"] != case.top:
        raise ValueError(f"expected {case.top} graph")
    with compile_ir(graph) as model:
        actual = first_difference(model, case)
    if expected != actual:
        raise ValueError(f"{case.top} {case.params}: expected first diff {expected}, got {actual}")
    return actual


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    binary = cli.parse_args().compiler.resolve()
    compiler = Compiler(binary)
    digest = sha256(binary.read_bytes()).hexdigest()
    cases = [c for c in load_cases() if c.top in FAULT_CASES]
    total = sum(len(c.vectors) for c in cases)
    if (len(cases), total) != (9, 930):
        raise ValueError("ORC coverage changed")
    for case in cases:
        exercise(compiler, case)
        print(case.top, case.params, len(case.vectors), "ok")
    for top, (params, *_) in FAULT_CASES.items():
        case, = (c for c in cases if (c.top, c.params) == (top, params))
        print(top, "fault detected", exercise(compiler, case, fault=True))
    if sha256(binary.read_bytes()).hexdigest() != digest:
        raise ValueError("compiler changed during run")
    version = subprocess.check_output(["llvm-config", "--version"], text=True).strip()
    print(f"LLVM {version} ORC passed {len(cases)} graphs, {total} samples, "
          f"{len(FAULT_CASES)} faults, compiler sha256 {digest}")


if __name__ == "__main__":
    main()
