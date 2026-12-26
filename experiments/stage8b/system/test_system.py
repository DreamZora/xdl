"""Independent preflight and fault injection for native MCU observation."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import audit, image_text, prepare, PROBES, REPLIES


class Recovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.work = Path(temp.name)
        cls.case = prepare(cls.work, "r4c", "basic")

    def test_external_pins_and_images(self):
        case = self.case
        self.assertFalse(case.ports.inputs.keys() & REPLIES.keys())
        self.assertTrue(REPLIES.keys() | PROBES.keys() <= case.ports.outputs.keys())
        for inputs, after, before in case.rows:
            self.assertEqual(inputs.keys() | {"clk"}, case.ports.inputs.keys())
            self.assertEqual(after.keys(), case.ports.outputs.keys())
            if before is not None:
                self.assertEqual(before.keys(), case.ports.outputs.keys())
        self.assertEqual(image_text(bytes(range(8))), "03020100\n07060504\n")
        for file, data in (("code.hex", case.reference.rom), ("data.hex", case.reference.ram)):
            self.assertEqual((self.work / file).read_text(), image_text(data))

    def test_recover_original_observations(self):
        for stage, profile in (("r4c", "basic"), ("r4c", "reboot"), ("r6a2", "irq")):
            with self.subTest(profile=profile), TemporaryDirectory() as path:
                case = self.case if profile == "basic" else prepare(Path(path), stage, profile)
                audit.check(case, case.rows)

    def test_scan_guard_and_reset(self):
        for pin, message in (("probe_ram", "RAM 0x800007fc"), ("probe_rom", "ROM 0x800003fc")):
            rows = self.case.rows.copy()
            inputs, post, pre = rows[-1]
            rows[-1] = inputs, post | {pin: 1}, pre
            with self.assertRaisesRegex(ValueError, "reset modified"):
                audit.check(self.case, rows)
            rows[-1] = inputs, post | {pin: 1}, pre | {pin: 1}
            with self.assertRaisesRegex(ValueError, message):
                audit.check(self.case, rows)
        with self.assertRaisesRegex(ValueError, "incomplete memory scan"):
            audit.check(self.case, rows[:-1])

    def test_reject_external_input_or_failed_transfer(self):
        rows = self.case.rows.copy()
        n = next(i for i, (_, _, pre) in enumerate(rows) if pre and pre["s0_rvalid"])
        inputs, post, pre = rows[n]
        rows[n] = dict(inputs, s0_rdata=pre["s0_rdata"]), post, pre
        with self.assertRaisesRegex(ValueError, f"sample {n+1}: external memory input"):
            audit.check(self.case, rows)
        rows[n] = inputs, post, dict(pre, s0_rdata=pre["s0_rdata"] ^ 1)
        with self.assertRaisesRegex(ValueError, "expected Event"):
            audit.check(self.case, rows)
