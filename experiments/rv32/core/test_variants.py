from dataclasses import asdict
from hashlib import sha256
import json
import unittest

from ..contract import BASE, DATA, EXIT
from .variants import FINAL, IMAGE, expected


class VariantTests(unittest.TestCase):
    def test_zero_register_and_control_flow(self):
        rows = expected()
        self.assertIsNone(rows[2].write)
        self.assertEqual(rows[5].write, (28, 1))
        self.assertIsNone(rows[7].write)
        self.assertEqual(rows[7].memory, ("R", DATA + 4, 15, 0x55AA55AA))
        self.assertEqual([c.next_pc - c.pc for c in rows[9:11]], [4, 8])
        self.assertNotIn(BASE + 44, [c.pc for c in rows])
        self.assertEqual(rows[-1].memory, ("W", EXIT, 15, 1))

    def test_sail_witness(self):
        # R0 tool versions and sail.json, --inst-limit 13. The stop loop gives
        # the final next_pc but is excluded from sail_trace(text)[:-1].
        rows = json.dumps([asdict(c) for c in expected()], sort_keys=True).encode()
        self.assertEqual(sha256(IMAGE).hexdigest(),
                         "fc2ba1feb5ab436b8bcaebae5221a6c43fe919aa35b25ed0cf63fa3c947fb06b")
        self.assertEqual(sha256(rows).hexdigest(),
                         "6247961a16ce1bda4cc68f726c459d05db6b8769d7672ca61227ab5fcdd57a84")
        self.assertEqual(sha256(FINAL).hexdigest(),
                         "cd4f81e7b2b2a32e051505c85fefce301ac3964b04736b97ed81af2ea1910de5")
