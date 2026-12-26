"""Check exception events even when UART and the RAM signature still look good."""
import unittest

from . import audit, firmware, system


class Exceptions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = firmware.expected()
        cls.rows = system.trace(cls.image)
        cls.result = audit.audit(cls.rows, cls.image, 0x1000)

    def test_resume_includes_back_to_back_exceptions(self):
        events = self.result["entries"]
        self.assertEqual(len(events), 16)
        self.assertEqual({e["cause"] for e in events}, set(range(8)) | {11})
        self.assertEqual([e["first"] for e in events].count("trap"), 11)
        for event in events:
            steps = [event[key] for key in ("trap_at", "handler_at", "return_at", "first_at")]
            self.assertTrue(all(a < b for a, b in zip(steps, steps[1:])))
        self.assertEqual(events[-1]["first"], "retire")
        self.assertEqual(self.result["commits"], 276)
        self.assertEqual(self.result["bus"]["uart"]["read_at"], 2971)

    def test_corrupt_one_observation_at_a_time(self):
        event = self.result["entries"][0]
        for when, phase, pin, reason in (
            ("trap_at", 2, "retire", "trap retirement"),
            ("trap_at", 2, "rd_we", "trap retirement"),
            ("trap_at", 1, "mepc", "updated CSR"),
            ("trap_at", 1, "mcause", "updated CSR"),
            ("trap_at", 1, "mtval", "updated CSR"),
            ("handler_at", 2, "rd_data", "old CSR result"),
            ("handler_at", 2, "csr_read", "csr_read"),
            ("return_at", 2, "next_pc", "MRET target"),
            ("return_at", 1, "mstatus", "MRET status"),
            ("first_at", 2, "pc", "first resumed PC"),
        ):
            with self.subTest(at=when, pin=pin):
                rows = self.rows.copy()
                i = event[when] - 1
                row = list(rows[i])
                mask = 1 if pin in ("retire", "rd_we", "csr_read") else 4
                row[phase] = row[phase] | {pin: row[phase][pin] ^ mask}
                rows[i] = tuple(row)
                with self.assertRaisesRegex(ValueError, f"sample {i+1} {reason}"):
                    audit.audit(rows, self.image, 0x1000)

    def test_missing_exit_is_not_success(self):
        with self.assertRaisesRegex(ValueError, "committed exit"):
            audit.audit(self.rows[:-1], self.image, 0x1000)
