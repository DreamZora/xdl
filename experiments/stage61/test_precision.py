"""Check SG13G2 transition and pin-load writeback against actual OpenSTA units."""
from hashlib import sha256
import os
from pathlib import Path
import random
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from extensions.ihp.sg13g2.engine.dual.report import check_environment
from extensions.ihp.sg13g2.engine.timing.common import binary32
from extensions.ihp.sg13g2.engine.timing.sg13g2 import LIBRARIES, LIBRARY_PREFIX

LIBERTY = os.getenv("XUMI_LIBERTY")


def environment(slew, load):
    return dict(ports=dict(d=dict(direction="input"), q=dict(direction="output")),
                settings=dict(input_transition_ns=slew, output_load_pf=load))


class PortPrecision(unittest.TestCase):
    def test_si_float_resolution(self):
        for value, unit in ((0.1, 1e-9), (0.05, 1e-12)):
            def stored(delta):
                return binary32((value + delta)*binary32(unit))
            self.assertNotEqual(stored(0), stored(1e-7))
            self.assertEqual(stored(0), stored(1e-12))

    def test_each_pin_requires_a_real_high_precision_measurement(self):
        report = environment("0.1", "0.05")
        lines = ("set_input_transition 0.099999994040 [get_ports {d}]\n"
                 "set_load -pin_load 0.050000000745 [get_ports {q}]\n")
        check_environment(lines, report)
        for changed in ("", lines + lines, lines.replace("{q}", "{d}"),
                        lines.replace("0.099999994040", "0.100000098348"),
                        lines.replace("0.050000000745", "0.050000101328")):
            with self.assertRaisesRegex(ValueError, "E_SDC"):
                check_environment(changed, report)

    @unittest.skipUnless(LIBERTY and shutil.which("sta"), "requires SG13G2 and OpenSTA 2.0.17")
    def test_actual_writeback_for_both_units(self):
        rng = random.Random(61)
        # Sweep different scales; deriving a tolerance from the two fixture values is insufficient.
        values = ["0.000001", "0.000007", "0.05", "0.1", "0.2", "1.125001", "20.23", "128"]
        values.extend(f"{rng.randrange(1, 1000000)/1000000:.6f}" for _ in range(120))
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"dut.v").write_text("module Test(d, q); input d; output q;\n"
                                      "sg13g2_buf_1 stage(.A(d), .X(q)); endmodule\n")
            script = ["read_liberty view.lib", "read_verilog dut.v", "link_design Test"]
            for i, value in enumerate(values):
                script.extend([f"set_input_transition {value} [get_ports d]",
                               f"set_load {value} [get_ports q]",
                               f"write_sdc -digits 12 -no_timestamp {i}.sdc"])
            (root/"test.tcl").write_text("\n".join(script)+"\n")
            for corner, checksum in LIBRARIES.items():
                source = Path(LIBERTY)/(LIBRARY_PREFIX+corner+".lib")
                self.assertEqual(sha256(source.read_bytes()).hexdigest(), checksum)
                shutil.copyfile(source, root/"view.lib")
                output = subprocess.check_output(["sta", "-no_init", "-no_splash", "-exit", "test.tcl"],
                                                 cwd=root, stderr=subprocess.STDOUT, timeout=60)
                self.assertEqual(output, b"")
                for i, value in enumerate(values):
                    path = root/f"{i}.sdc"
                    check_environment(path.read_text(), environment(value, value))
                    path.unlink()
