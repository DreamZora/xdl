"""Probe Icarus vector alias costs on two renderings of a single mapped graph."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter

from ..rtl_map.audit import require
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest
from ..stage13.hardware import logic
from ..syntax.check import simulate
from ..syntax.verify_rtl import ROOT, run, write_dut
from . import meter
from .hardware import without_aliases
from .runner import HERE, LIB


def probe(work, compiler, library, timeout):
    case = meter(65, 9)
    cmd = [compiler, HERE/"CircularMeter.xum", "--library", f"std.words={library}"]
    write_dut(work, success(invoke(work, cmd, "--emit", "sv")), "sv")
    run(work, "yosys", "-q", "-p",
        "read_verilog -sv dut.sv; proc; hierarchy -check -top CircularMeter; check -assert; "
        "synth -top CircularMeter -flatten -noabc; check -assert; scc -expect 0; "
        "write_json packed.json; write_verilog -noattr packed.v; splitnets; "
        "write_json split.json; write_verilog -noattr split.v")
    graphs = [json.loads((work/f"{key}.json").read_text())["modules"] for key in ("packed", "split")]
    require(without_aliases(graphs[0]) == without_aliases(graphs[1]), "different circuits")
    data = dict(compiler=digest(compiler), logic=logic(graphs[0][case.name]),
                timeout_s=timeout, sha256={}, measurements=[])
    for count in (8, len(case.vectors)):
        for label in ("packed", "split"):
            verilog = work/f"{label}.v"
            data["sha256"][label] = digest(verilog)
            (work/"dut.v").write_bytes(verilog.read_bytes())
            start = perf_counter()
            try:
                simulate(work, case, case.vectors[:count], "v", simulation_timeout=timeout)
                verdict = "passed"
            except subprocess.TimeoutExpired as exc:
                if exc.cmd != ("vvp", "sim") or label != "packed" or count == 8:
                    raise
                verdict = "timeout"
            data["measurements"].append(dict(count=count, names=label, status=verdict,
                                              seconds=round(perf_counter()-start, 4)))
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT/"target/release/xumi")
    parser.add_argument("--library", type=Path, default=LIB)
    parser.add_argument("--timeout", type=int, default=15)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="xumi-alias-") as temp:
        result = probe(Path(temp), args.compiler.resolve(), args.library.resolve(), args.timeout)
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
