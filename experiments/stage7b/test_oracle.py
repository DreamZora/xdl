from fractions import Fraction
import unittest

from .oracle import A, CASES, DIGEST, SKEW_A, fingerprint


class TestReference(unittest.TestCase):
    def test_inventory(self):
        self.assertEqual(fingerprint(), DIGEST)
        self.assertEqual(len({c.name for c in CASES}), 32)
        self.assertEqual(sum(bool(c.code) for c in CASES), 21)

    def test_term_signs_and_extrema(self):
        for budget in (A, SKEW_A):
            lo, hi, setup, hold, early, late = map(Fraction, budget.terms)
            self.assertEqual(lo - hold - late, Fraction(budget.min_ns))
            self.assertEqual(hi + setup - early, Fraction(budget.max_ns))

    def test_sources_reference_actual_tokens(self):
        for case in CASES:
            if case.code:
                continue
            files = {"Pair.xdlt": case.board, "Lane.xdl": case.lane, **dict(case.extras)}
            for budget in case.budgets:
                for path, row, col in budget.sources:
                    part = files[path].splitlines()[row - 1][col - 1:]
                    self.assertTrue(part.startswith(f"{budget.direction} {budget.port} "), case.name)
            for _, (path, row, col) in case.requirements:
                part = files[path].splitlines()[row - 1][col - 1:]
                self.assertTrue(part.startswith(("clock ", "@period(")), case.name)
