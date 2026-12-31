"""End-to-end regression cases for reset feedback and address changes."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import firmware, live, replay, system


class MCU(unittest.TestCase):
    def test_watchdog_resets_live_outputs_and_reboots_once(self):
        rows = system.trace("full", firmware.expected(True), reboot=True)
        result = live.restart(rows)
        self.assertEqual((result["reset"], result["exit_at"]), (476, 1615))
        for n, pin in ((475, "wd_cause"), (476, "gpio_out"), (476, "cs_n")):
            broken = rows.copy()
            ins, after, old = rows[n-1]
            broken[n-1] = ins, after | {pin: 1 - after[pin]}, old
            with self.assertRaisesRegex(ValueError, "watchdog"):
                live.restart(broken)

    @unittest.skipUnless(Path("target/release/xumi").is_file(), "requires cargo build --release")
    def test_narrow_load_never_pops_uart_after_relocation(self):
        compiler = Path("target/release/xumi").resolve()
        # Replace only LW t0,4(s0) with LB, LBU, LH or LHU in the same word.
        # Probe upper lanes too, so guarding just the first byte cannot pass.
        for name, base in (("full", 0x1000), ("moved", 0x2000), ("full", 0x1000)):
            with TemporaryDirectory() as temp:
                work = Path(temp)
                design = replay.project(work, name)
                image = bytearray(firmware.expected(True, base))
                self.assertEqual(image[0x70:0x74], bytes.fromhex("83224400"))
                for word in (0x00440283, 0x00744283, 0x00441283, 0x00645283):
                    with self.subTest(profile=name, insn=hex(word)):
                        image[0x70:0x74] = word.to_bytes(4, "little")
                        rows = system.trace(name, image, stop_on_fault=True)
                        pre = rows[-1][2]
                        self.assertEqual((pre["pc"], pre["insn"], pre["fault"], pre["uart_irq"]),
                                         (0x80000070, word, 5, 1))
                        for _, _, p in rows:
                            self.assertFalse(p["retire"] and p["pc"] == 0x80000070)
                            self.assertFalse(p["m0_arvalid"] and p["m0_araddr"] == base+4)
                            self.assertFalse(p["psel"] and p["paddr"] == base+4)
                        replay.run(work, {"interpreter": compiler}, design, rows, quick=True)
