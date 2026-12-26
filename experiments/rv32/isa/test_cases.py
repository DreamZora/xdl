import unittest

from ..contract import BASE, SIZE
from ..core.oracle import vectors
from .cases import STOPS, kernel_signature, stops


class BoundaryTests(unittest.TestCase):
    def test_stop_boundary(self):
        seen = set()
        for case in stops():
            with self.subTest(case=case.name):
                seen.add(case.fault)
                rows, summary = vectors(case, {})
                self.assertEqual(rows[-1][1]["fault"], case.fault)
                self.assertEqual(rows[-1][1], rows[-2][1])
                self.assertEqual(rows[-1][1]["insn"], STOPS[case.name][1])
                self.assertEqual(sum(old.get("retire", 0) for _, _, old in rows),
                                 len(case.commits))
                self.assertEqual(len(summary["data"]), int(case.fault == 5))
                self.assertEqual(summary["requests"], len(case.commits)+1+int(case.fault == 5))
        self.assertEqual(seen, set(range(1, 8)))

    def test_rejected_lanes(self):
        expected = {"lb_x0_error": (3, 8, 0, 0), "sb_error": (3, 8, 1, 0xFF000000),
                    "sh_error": (2, 12, 1, 0xFFFF0000), "sw_error": (0, 15, 1, 0xFFFFFFFF)}
        for case in stops():
            if pins := case.failed_request:
                self.assertEqual((pins["addr"]-BASE-SIZE, pins["strb"], pins["write_en"],
                                  pins["wdata"]), expected.pop(case.name))
        self.assertFalse(expected)

    def test_signature(self):
        self.assertEqual(kernel_signature(), 0xCCC5E340)
