"""Avoid accepting a correct final log with a broken service boundary or wiring."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..mcu import replay
from ..stage5.runner import edit
from ..stage7a.runner import invoke, success
from . import audit, firmware, generate, system, wiring

COMPILER = Path("target/release/xumi").resolve()


class Service(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = system.trace(firmware.expected())

    def test_return_before_next_commit(self):
        report = audit.boundaries(self.rows, False)
        self.assertEqual(report["entries"], [416, 723, 970, 1217, 1419])
        self.assertEqual(report["returns"], [722, 969, 1216, 1418, 1656])
        self.assertEqual(report["resume"], 1665)
        with self.assertRaisesRegex(ValueError, "polling enable"):
            audit.boundaries(self.rows, True)

    def test_pinned_first_error(self):
        for n, side, field, value, error in (
            (416, 2, "interrupt", 0, "exception"),
            (416, 2, "m0_arvalid", 1, "side effect"),
            (416, 1, "mepc", firmware.RESUME + 4, "mepc"),
            (722, 1, "mstatus", 0x1880, "MRET"),
            (723, 2, "mip", 0x88, "eligibility"),
            (970, 1, "mcause", 0x80000003, "mcause"),
            (1217, 1, "mtval", 0x78, "mtval"),
            (1665, 2, "pc", firmware.RESUME + 4, "commit PC"),
        ):
            with self.subTest(sample=n, field=field):
                rows = self.rows.copy()
                changed = list(rows[n-1])
                changed[side] = changed[side] | {field: value}
                rows[n-1] = tuple(changed)
                with self.assertRaisesRegex(ValueError, f"sample {n}.*{error}"):
                    audit.boundaries(rows, False)

    def test_claim_byte_address(self):
        for base in (0x1000, 0x2000):
            rows, trap = audit.narrow_claim(firmware.expected(base), base)
            self.assertEqual(trap, dict(pc=0x80000234, mtval=base+0x79, mcause=5, sample=544))
            self.assertEqual(rows[-1][1]["irq_pending"], 3)


@unittest.skipUnless(COMPILER.is_file(), "requires cargo build --release")
class Wiring(unittest.TestCase):
    def test_equal_width_swaps_and_wrong_gpio_bit_compile_but_fail_check(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            generate.project(path, "irq")
            cmd = [COMPILER, *replay.command(path, "Mcu")]
            for file, old, new, error in (
                ("Mcu", "i2c.i2c_irq, spi.spi_irq", "spi.spi_irq, i2c.i2c_irq", "bind_controller"),
                ("Mcu", "bit_at(gpio_in, 0)", "bit_at(gpio_in, 1)", "bind_controller"),
                ("Mcu", "msip = soft.msip,", "msip = timebase.mtip,", "soc.msip"),
                ("CoreAxi", "mtip = mtip", "mtip = meip", "cpu.mtip"),
            ):
                with self.subTest(change=new):
                    source = path / (file + ".xdl")
                    original = source.read_text()
                    source.write_text(edit(original, old, new))
                    try:
                        mapping, ir = (json.loads(success(invoke(path, cmd, "--emit", fmt)))
                                       for fmt in ("map", "ir"))
                        with self.assertRaisesRegex(ValueError, error):
                            wiring.check("full", mapping, ir)
                    finally:
                        source.write_text(original)


if __name__ == "__main__":
    unittest.main()
