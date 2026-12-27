"""Offline firmware runs with explicit checks on CPU and physical RAM observations."""
import unittest

from . import board, cpu, firmware as fw


class Reference(unittest.TestCase):
    def test_core_and_profile_selection(self):
        with self.assertRaisesRegex(ValueError, "core"):
            board.trace("unknown", "quiet")
        with self.assertRaisesRegex(ValueError, "profile"):
            board.trace("old", "unknown")

    def test_six_program_runs(self):
        for core in ("old", "pipe"):
            for profile in fw.PROFILES:
                with self.subTest(core=core, profile=profile):
                    rows = board.trace(core, profile)
                    self.assertIsNone(rows[0][2])
                    self.assertEqual(rows[0][1]["local_addr"], fw.BASE)
                    self.assertFalse(any(pins["scan"] for pins, _, _ in rows))
                    result = cpu.audit(rows, profile)
                    self.assertEqual(result["services"], [4, 2] if profile == "retry" else [2])
                    self.assertEqual(bool(result["overlap"]), core == "pipe")
                    self.check_probes(core, rows)
                    self.check_ram(profile, rows)

    def check_probes(self, core, rows):
        # Boot ROM produces the instruction after accepting AR. The R6a.2
        # path takes two more edges for decode and execute than the pipe.
        first = rows[4 if core == "pipe" else 6][2]
        self.assertEqual((first["retire"], first["rd"], first["rd_data"]), (1, 8, fw.CONTROL))
        self.assertEqual(first["mem_rd_data"], 0)
        read = next(pre for _, _, pre in rows[1:] if pre["rd_fire"] and pre["grant_dma"])
        self.assertEqual((read["grant_addr"], read["mem_rd_data"]), (fw.SRC, 0xC0804000))

    def check_ram(self, profile, rows):
        writes = []
        collisions = 0
        for _, post, pre in rows[1:]:
            collisions += pre["c_req"] and pre["d_req"]
            if pre["wr_fire"] and pre["grant_dma"]:
                writes.append((pre["grant_addr"], pre["wr_strb"]))
            if not pre["irq"] and post["irq"]:
                self.assertEqual((pre["d_bvalid"], pre["d_bready"]), (1, 1))
                if post["error"]:
                    # The failed write response does not roll back this burst.
                    self.assertEqual((pre["d_bresp"], len(writes)), (2, 4))
        self.assertEqual(bool(collisions), profile == "race")
        expected = [(fw.DST+4*i, 15 if i < 63 else 1) for i in range(64)]
        self.assertEqual(writes, (expected[:4] if profile == "retry" else []) + expected)
