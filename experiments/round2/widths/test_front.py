"""Keep cases that only one of the two spellings handles."""
import unittest

from .front import CASES, advice, probe


class WidthRules(unittest.TestCase):
    def test_design(self):
        tests = {key: (source, code, site) for key, source, code, site in CASES}
        self.assertEqual(len(tests), len(CASES))
        self.assertEqual(tests["inner"][1], "")
        self.assertEqual(tests["outer"][1:], ("E_TYPE", "?"))
        self.assertEqual(tests["wrap_context"][1:], ("E_TYPE", "+%"))
        self.assertEqual(tests["wrap"][1], "")
        for source, code, token in tests.values():
            self.assertIn(token, probe(source).splitlines()[1])
            self.assertEqual(bool(code), bool(token))

    def test_advice(self):
        error = dict(message="cannot infer width of two untyped operands", code="E_TYPE", token="?")
        self.assertIn("selection", advice(error))
        self.assertIn("operand", advice(error | dict(token="+%")))
        self.assertIsNone(advice(error | dict(code="E_RANGE")))
        self.assertIsNone(advice(error | dict(message="expected bit, got uint")))
