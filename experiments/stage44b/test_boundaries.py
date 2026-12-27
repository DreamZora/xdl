"""Observe the emitted circuit and check constant diagnostics through the CLI."""

from pathlib import Path
import os
from shutil import which
from subprocess import run
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

HERE = Path(__file__).resolve().parent
XDL = Path(os.environ.get("XDL_COMPILER", "target/release/xdl")).resolve()


@skipUnless(XDL.is_file(), "requires the built Rust binary")
class Boundaries(TestCase):
    def test_known_signal_in_parameter_and_width(self):
        for src, extra, loc, message in (
            ("Parent.xdl", ("--lib", "Leaf.xdl"), "3:31", "at Parent.u"),
            ("ClockWidth.xdl", (), "6:24", "in ClockWidth"),
        ):
            result = run([XDL, src, *extra, "--emit", "ir"], cwd=HERE,
                         text=True, capture_output=True, timeout=10)
            self.assertEqual((result.returncode, result.stdout), (1, ""))
            self.assertIn(f"{src}:{loc}: E_CONST:", result.stderr)
            self.assertIn("got signal n", result.stderr)
            self.assertIn(message, result.stderr)

    @skipUnless(all(which(tool) for tool in ("iverilog", "vvp", "yosys")), "requires Icarus and Yosys")
    def test_nested_select_through_four_backends(self):
        with TemporaryDirectory() as work:
            def invoke(*args):
                return run(args, cwd=work, check=True, text=True, capture_output=True, timeout=20).stdout

            for fmt in ("sv", "v", "rtlil", "gates"):
                with self.subTest(backend=fmt):
                    invoke(XDL, HERE/"Condition.xdl", "--emit", fmt, "-o", fmt)
                    source = fmt
                    if fmt in {"rtlil", "gates"}:
                        invoke("yosys", "-qp", f"read_rtlil {fmt}; check -assert; write_verilog -noattr raw.v")
                        source = "raw.v"
                    invoke("iverilog", "-g2012" if fmt == "sv" else "-g2001", "-tnull", source)
                    invoke("iverilog", "-g2012", "-s", "tb", "-o", "sim", source, HERE/"check.sv")
                    self.assertEqual(invoke("vvp", "sim").strip(), "PASS")
