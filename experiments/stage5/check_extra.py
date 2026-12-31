"""Additional RTL-only check of the whole next inventory and nested sizing probes."""

import argparse
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from ..example_history import ROOT as ORIGINAL
from ..syntax import check, suite, verilog_probes
from ..syntax.frontend import compile_source
from ..syntax.verify_rtl import ROOT, check_language, run, yosys_read
from .runner import Compiler


def verify(compiler, target, source, params, vectors, *, reference=None):
    # Keep the original pin contract independent of the modern design.
    # The DUT always comes from the current example, never the frozen copy.
    interface = compile_source(source if reference is None else reference, params)
    with TemporaryDirectory() as temp:
        work = Path(temp)
        compiler.invoke(work, source, params, target)
        check_language(work, target)
        check.simulate(work, interface, vectors, target)
        check.synthesize(work, interface.name, target)


def check_concat(compiler, target):
    """A widened operand can silently push the other byte out of a concatenation."""
    source = """module Packed(in a:uint[16], in sel:bit,
        out masked:uint[16], out merged:uint[16], out flipped:uint[16],
        out chosen:uint[16], out left:uint[16]) {
        let hi = slice(a, 15, 8)
        drive masked = cat(hi, slice(a, 7, 0) & 127)
        drive merged = cat(hi, 128 | slice(a, 7, 0))
        drive flipped = cat(hi, slice(a, 7, 0) ^ 255)
        drive chosen = cat(hi, sel ? slice(a, 7, 0) : 42)
        drive left = cat(slice(a, 7, 0) & 127, hi)
    }"""
    vectors = []
    for a in (0, 0xffff, 0x81aa, *(1 << i for i in range(16))):
        for sel in (0, 1):
            outputs = dict(masked=a & 0xff7f, merged=a | 128, flipped=a ^ 255,
                           chosen=a if sel else (a & 0xff00) | 42,
                           left=((a & 127) << 8) | (a >> 8))
            vectors.append((dict(a=a, sel=sel), outputs))
    interface = compile_source(source, {})
    with TemporaryDirectory() as temp:
        work = Path(temp)
        compiler.invoke(work, source, {}, target)
        check_language(work, target)
        check.simulate(work, interface, vectors, target)
        run(work, "yosys", "-q", "-p", f"{yosys_read(target)}; synth -top Packed -noabc; "
            "check -assert; write_verilog -noattr mapped.v")
        (work / "mapped.v").replace(work / "dut.v")
        check_language(work, "v")
        check.simulate(work, interface, vectors, "v")
    print(target, len(vectors), "packed width samples passed before and after synthesis")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    compiler = Compiler(cli.parse_args().compiler.resolve(strict=True))
    print(compiler.executable, sha256(compiler.executable.read_bytes()).hexdigest())
    cases = list(suite.cases(("next",)))
    total = sum(len(v) for _, _, v in cases)
    if (len({name for name, _, _ in cases}), len(cases), total) != (14, 36, 3746):
        raise ValueError("unexpected next inventory")
    for target in ("sv", "v"):
        check_concat(compiler, target)
        for name, params, vectors in cases:
            path = Path("examples") / name / "next.xdl"
            verify(compiler, target, (ROOT / path).read_text(), params, vectors,
                   reference=(ORIGINAL / path).read_text())
        nested = 0
        for width in (1, 2, 8, 33, 65):
            vectors = list(verilog_probes.vectors(width))
            verify(compiler, target, verilog_probes.SIZING, {"W": width}, vectors)
            nested += len(vectors)
        if nested != 190:
            raise ValueError("unexpected nested sizing inventory")
        print(target, len(cases), "configurations,", total, "vectors,", nested, "nested samples passed")


if __name__ == "__main__":
    main()
