"""Rebuild all three sets of signatures and check every export against its archive."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..baselines.runner import interface, replay_hw
from .. import fft
from ..conv.audit import digest
from ..narrow_fix import library
from ..stage7a.runner import invoke, success
from ..legacy_release import ROOT as V1
from ..syntax.verify_rtl import run, write_dut
from . import HERE, SAMPLES, TARGETS, original, updated_archive
from .check import sources
from .migrate import replace


def verify(old, new, *, historical=False):
    baseline = json.loads((HERE / "baseline.json").read_bytes())
    candidate = json.loads((HERE / "results.json").read_bytes()) if historical else updated_archive()
    for top in SAMPLES:
        with TemporaryDirectory(prefix="xumi-17-signature-") as tmp:
            work = Path(tmp)
            case = original(work, top)
            reference = None
            for compiler, arm, records in [(old, "original", baseline), (new, "original", candidate),
                                           (new, "trial", candidate)]:
                if arm == "trial":
                    replace(top, work, case, historical=historical)
                entry = records[arm][top]
                files = sources(work)
                if files != entry["sources"]:
                    raise ValueError(f"{top}: stale sources")
                cmd = [compiler, top + ".xdl"]
                for path in sorted(files.keys() - {cmd[1]}):
                    cmd.extend(("--lib", path))
                signature = json.loads(success(invoke(work, cmd, "--emit", "signature")))
                if reference is None:
                    reference = signature
                if signature != reference:
                    raise ValueError(f"{top} {arm}: top-level signature changed")
                for target in TARGETS:
                    data = success(invoke(work, cmd, "--emit", target, timeout=90)).encode()
                    saved = entry["hardware"][target]
                    if sha256(data).hexdigest() != saved["sha256"] or len(data) != saved["bytes"]:
                        raise ValueError(f"{top} {arm}: {target} export changed")
            print(top, digest(reference), "12 exports verified")


def fft_cost(compiler, *, historical=False):
    """Post-hoc SV ablation. Keep the 1,610-edge pin contract for both hybrids."""
    case = interface(fft, fft.suite()[0])
    counts = {}
    for extend, narrow in ((False, False), (True, False), (False, True), (True, True)):
        cmd = [compiler, V1 / "examples/fft/Fft4.xdl"]
        for enabled, name, lib in ((extend, "Butterfly8", "XExtend"), (narrow, "Narrow8", "XNarrow")):
            directory = HERE / "trial" if enabled else V1 / "examples/fft"
            cmd.extend(("--lib", directory / (name + (".xum" if enabled else ".xdl"))))
            if enabled:
                cmd.extend(("--lib", library(V1 / "stdlib/trial" / f"{lib}.xdl", historical)))
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            write_dut(work, success(invoke(work, cmd, "--emit", "sv")), "sv")
            replay_hw(work, case, "sv", None)
            run(work, "yosys", "-q", "-p", "read_verilog -sv dut.sv; synth -top Fft4 -flatten "
                "-noabc; check -assert; write_json mapped.json; write_verilog -noattr mapped.v")
            write_dut(work, (work / "mapped.v").read_text(), "v")
            replay_hw(work, case, "v", None)
            cells = json.loads((work / "mapped.json").read_bytes())["modules"]["Fft4"]["cells"]
            kinds = Counter(c["type"] for c in cells.values() if c["type"] != "$scopeinfo")
            counts[extend, narrow] = kinds
            print("XExtend", extend, "XNarrow", narrow, sum(kinds.values()), kinds)
    if any(counts[True, flag] != counts[False, flag] for flag in (False, True)):
        raise ValueError("extension alone changed the SV cell histogram")
    delta = counts[False, True].copy()
    delta.subtract(counts[False, False])
    expected = {"$_AND_": 16, "$_NOT_": 16, "$_OR_": 32, "$_XOR_": -16} if historical else {}
    if {k: v for k, v in delta.items() if v} != expected:
        raise ValueError("review changed FFT saturation cost")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--fft-cost", action="store_true", help="also replay SV hybrids using Icarus and Yosys")
    parser.add_argument("--historical", action="store_true", help="reproduce the original FFT cost")
    args = parser.parse_args()
    verify(args.baseline.resolve(strict=True), args.compiler.resolve(strict=True), historical=args.historical)
    if args.fft_cost:
        fft_cost(args.compiler.resolve(strict=True), historical=args.historical)


if __name__ == "__main__":
    main()
