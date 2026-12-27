from hashlib import sha256
import unittest

from ..bytespec import copy
from ..bytespec.cases import IMAGE
from . import A, B, cases
from .target import observe


class TestTarget(unittest.TestCase):
    def test_applied(self):
        groups = cases()
        stats = observe(groups["resets"])
        self.assertEqual((stats["reset_applied"], stats["reset_unpaired"]), (23, 7))
        stats = observe(groups["write_error"])
        self.assertEqual(stats["failed_b_applied"], 6)
        self.assertEqual(stats["applied_bytes"], 32+7+41)
        stats = observe(groups["read_error"])
        self.assertEqual(stats["applied_bytes"], 4*16+43)
        self.assertEqual(stats["image_sha256"], sha256(copy(IMAGE, A, B, 43)).hexdigest())

    def test_target_sees_damage_without_task_checker(self):
        rows = cases()["basic"]
        for pin, field, bits, reason in (("r", "rdata", 8, "read does not match"),
                                         ("aw", "awaddr", 4, "missing write"),
                                         ("w", "wstrb", 8, "applied mask"),
                                         ("w", "wdata", 1, "lane 0")):
            for inp, _, pre in rows:
                signals = inp if pin == "r" else pre
                if signals[pin+"valid"]:
                    with self.subTest(pin=field), self.assertRaisesRegex(ValueError, reason):
                        signals[field] ^= bits
                        observe(rows)
                    signals[field] ^= bits
                    break
            else:
                self.fail(f"{pin} not exercised")
