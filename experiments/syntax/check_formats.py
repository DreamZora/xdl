"""Run both RTL regressions, then compare every shared specialization across dialects."""

import argparse
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory

from . import (check, check_channels, check_clocks, check_edges, check_fifo, check_instances,
               check_ram, check_storage_netlists, equivalence, verify_rtl, verilog_probes)
from .frontend import compile_source
from .suite import corpus, VARIANTS, cases
from .verify_rtl import ToolFailure, write_dut


def dialect_control(work):
    # A renamed SystemVerilog file must fail before the testbench can hide it.
    source = "module Cast(input wire a, output wire q); assign q = 1'(a); endmodule\n"
    write_dut(work, source, "sv")
    try:
        write_dut(work, source, "v")
    except ToolFailure as exc:
        if exc.tool != "iverilog" or exc.code != 1 or "SystemVerilog" not in str(exc):
            raise
        print("Negative control: Verilog-2001 rejected a SystemVerilog size cast")
        return
    raise RuntimeError("SystemVerilog size cast accepted as Verilog-2001")


def cross_check(work):
    count = 0
    for circuit, params, _ in cases():
        for variant in VARIANTS:
            source = corpus() / circuit / f"{variant}.xdl"
            try:
                design = compile_source(source.read_text(), params)
                equivalence.compare(work, design, design, "sv", "v")
            except (ValueError, RuntimeError, OSError, TimeoutExpired) as exc:
                raise SystemExit(f"sv vs v {source.relative_to(corpus().parent)} {params}: {exc}") from exc
            count += 1
    print(f"sv vs v: {count} same-cycle equivalence checks passed")


def regression(work, target):
    rows = [row for variant in VARIANTS for row in check.verify(variant, target)]
    configs = sum(row["configs"] for row in rows)
    vectors = sum(row["vectors"] for row in rows)
    print(f"{target}: {len(rows)} sources, {configs} configurations, {vectors} samples passed")
    verilog_probes.verify(work, target)
    verify_rtl.verify([*VARIANTS, "--target", target])
    equivalence.verify(work, target)
    for suite in (check_edges, check_clocks, check_instances, check_ram, check_fifo,
                  check_channels, check_storage_netlists):
        suite.main(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", choices=("sv", "v"),
                        help="run only this dialect, skipping cross-dialect checks")
    target = parser.parse_args().target
    targets = (target,) if target else ("sv", "v")
    for dialect in targets:
        print(f"Running {dialect} regression", flush=True)
        with TemporaryDirectory() as tmp:
            regression(Path(tmp), dialect)
    if not target:
        with TemporaryDirectory() as tmp:
            dialect_control(Path(tmp))
            cross_check(Path(tmp))


if __name__ == "__main__":
    main()
