"""Independently check the conversion of sustained R3 stops into one trap edge."""
import unittest

from ..rv32.contract import BASE
from ..rv32.isa.cases import stops
from . import compat


class StopBoundaries(unittest.TestCase):
    def test_one_entry_per_stop_and_reset_between_cases(self):
        rows = []
        causes = {}
        for case in stops():
            start = len(rows)
            saved = compat.append(rows, case)
            causes[case.name] = (saved["cause"], saved["mtval"])
            part = rows[start:]
            self.assertEqual(part[0][0]["rst"], 1)
            if start:
                self.assertEqual(part[0][2], rows[start-1][1])
            self.assertTrue(all(set(before) == set(after) for _, after, before in part))
            self.assertEqual(sum(p["trap"] for _, _, p in part), 1)
            self.assertEqual(sum(p["retire"] for _, _, p in part), len(case.commits))
            _, entry, prior = part[-1]
            self.assertEqual((entry["addr"], entry["fetch"], entry["req_valid"]), (BASE, 1, 1))
            self.assertEqual((entry["mepc"], entry["mcause"]), (prior["pc"], saved["cause"]))
            self.assertFalse(any(p["fault"] for _, p, _ in part))
        self.assertEqual(len(causes), 26)
        self.assertEqual({v[0] for v in causes.values()}, set(range(8)) | {11})
        self.assertEqual(causes["lw_align"], (4, BASE+2))
        self.assertEqual(causes["sh_align"], (6, BASE+1))
        self.assertEqual(causes["not_taken"], (11, 0))
        self.assertEqual(causes["taken_align"], (0, BASE+2))
