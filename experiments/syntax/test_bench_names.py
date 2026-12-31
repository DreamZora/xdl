"""Exercise shared vector replay with valid Xumi names that collide in SV."""

import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from .check import simulate
from .measure_backends import bench_ports
from .project import Project
from .verify_rtl import ROOT, ToolFailure, check_language, run


@unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "requires Icarus")
class BenchNames(unittest.TestCase):
    def replay(self, top, source, vectors, *, leaf=None, mismatch=None):
        sources = {"top.xum": source}
        if leaf:
            sources["leaf.xum"] = leaf
        build = Project().build(sources, top)
        interface = bench_ports(build.definitions[top])
        for target in ("sv", "v"):
            with self.subTest(target=target), TemporaryDirectory() as tmp:
                work = Path(tmp)
                if compiler := os.environ.get("XUMI_COMPILER"):
                    for path, text in sources.items():
                        (work / path).write_text(text)
                    libs = ["--lib", "leaf.xum"] if leaf else []
                    run(work, str(Path(compiler).resolve()), "top.xum", *libs,
                        "--emit", target, "-o", f"dut.{target}")
                else:
                    (work / f"dut.{target}").write_text(build.rtl(target=target))
                check_language(work, target)
                if mismatch is None:
                    simulate(work, interface, vectors, target)
                    if "soft" in interface.outputs:
                        self.assertIn(r".\soft (port$soft)", (work / "tb.sv").read_text())
                else:
                    with self.assertRaises(ToolFailure) as error:
                        simulate(work, interface, vectors, target)
                    self.assertEqual((error.exception.tool, error.exception.code), ("vvp", 1))
                    self.assertIn(mismatch, str(error.exception))

    def test_names(self):
        for top, pin, pout in [
            ("Frame", "samples", "bins"),  # Original FFT spelling.
            ("Probe", "samples", "y"),
            ("Probe", "i", "dut"),
            ("Probe", "expected_q", "q"),
            ("Probe", "a", "bins"),
            ("Probe", "a", "soft"),
            ("always", "input", "output"),
            ("tb", "a", "b"),
        ]:
            with self.subTest(top=top, pin=pin, pout=pout):
                self.replay(top, f"module {top}(in {pin}: bit, out {pout}: bit) "
                            f"{{ drive {pout} = {pin} }}",
                            [({pin: bit}, {pout: bit}) for bit in (0, 1)])

    def test_child_named_tb(self):
        source = """module Top(in x: bit, out y: bit) {
            inst p = tb(a = x)
            drive y = p.b
        }"""
        self.replay("Top", source, [({"x": bit}, {"y": bit}) for bit in (0, 1)],
                    leaf="module tb(in a: bit, out b: bit) { drive b = a }")

    def test_output_only(self):
        self.replay("Top", "module Top(out samples: bit) { drive samples = 1 }",
                    [({}, {"samples": 1})])
        self.replay("Top", "module Top(out samples: bit) { drive samples = 0 }",
                    [({}, {"samples": 1})], mismatch="sample 1: samples=0 expected_samples=1 inputs=-")

    def test_clock_and_diagnostics(self):
        source = """module Probe(in edge: clock, in rst: bit, in before_bins: bit,
                                 in expected_bins: bit, out bins: bit) {
            sync falling(edge) reset high(rst) {
                reg q: bit = 0
                next q = before_bins
                drive bins = q
            }
        }"""
        vectors = [
            (dict(rst=r, before_bins=a, expected_bins=b), dict(bins=after), dict(bins=before))
            for r, a, b, after, before in [(1, 1, 1, 0, 0), (0, 1, 0, 1, 0), (0, 0, 1, 0, 1)]
        ]
        self.replay("Probe", source, vectors)
        self.replay("Probe", source.replace("next q = before_bins", "next q = expected_bins"),
                    vectors, mismatch="sample 2: bins=0 expected_bins=1 inputs=010")
        fault = source.replace("drive bins = q", "drive bins = q | (before_bins & !expected_bins)")
        self.replay("Probe", fault, vectors, mismatch="sample 2: bins=1 before_bins=0 inputs=010")

    @unittest.skipUnless(os.environ.get("XUMI_COMPILER") and shutil.which("yosys"),
                         "requires XUMI_COMPILER and Yosys for nine-path FFT replay")
    def test_original_fft_ports(self):
        from types import SimpleNamespace

        from .. import fft
        from ..baselines.runner import execute, interface

        # Restore only the pin names in a private copy. Reuse all archived input
        # bits, expected values, source mutations and first-difference checks.
        changes = {"in_frame": "samples", "spectrum": "bins"}

        def rename(pins):
            return {changes.get(k, k): v for k, v in pins.items()}

        rows, _ = fft.suite()
        faults = {key: (*edit, (n, phase, changes.get(pin, pin), want, got))
                  for key, (*edit, (n, phase, pin, want, got)) in fft.FAULTS.items()}
        with TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / fft.SOURCES[0].name
            text = (ROOT / fft.SOURCES[0]).read_text()
            for old, original in changes.items():
                self.assertIn(old, text)
                text = text.replace(old, original)
            path.write_text(text)
            spec = SimpleNamespace(SOURCES=(path, *fft.SOURCES[1:]), GRAPH=fft.GRAPH,
                                   INPUTS=rename(fft.INPUTS), OUTPUTS=rename(fft.OUTPUTS),
                                   FAULTS=faults)
            case = interface(spec, [tuple(map(rename, row)) for row in rows])
            compiler = Path(os.environ["XUMI_COMPILER"]).resolve(strict=True)
            for fault in (None, *faults):
                with self.subTest(fault=fault):
                    result = execute(spec, case, {"interpreter": compiler}, False, fault)
                    self.assertEqual(result["hardware"].keys(), {"sv", "v", "rtlil", "gates"})
