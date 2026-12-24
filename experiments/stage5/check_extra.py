"""Additional RTL-only check of the whole next inventory and nested sizing probes."""

import argparse
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from ..syntax import check, suite, verilog_probes
from ..syntax.frontend import compile_source
from ..syntax.verify_rtl import ROOT, check_language
from .runner import Compiler


def verify(compiler, target, source, params, vectors):
    # The reference provides the public interface and clock for the testbench.
    # Only the external compiler writes the design.
    interface = compile_source(source, params)
    with TemporaryDirectory() as temp:
        work = Path(temp)
        compiler.invoke(work, source, params, target)
        check_language(work, target)
        check.simulate(work, interface, vectors, target)
        check.synthesize(work, interface.name, target)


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
        for name, params, vectors in cases:
            source = (ROOT / "examples" / name / "next.xdl").read_text()
            verify(compiler, target, source, params, vectors)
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
