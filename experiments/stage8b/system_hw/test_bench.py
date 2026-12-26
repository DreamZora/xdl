"""The replay oracle must catch drift on either side of an active edge."""
from types import SimpleNamespace
import unittest

from .bench import compare


class Replay(unittest.TestCase):
    def setUp(self):
        rows = [({}, dict(a=0, b=1), None), ({}, dict(a=1, b=3), dict(a=0, b=2))]
        self.case = SimpleNamespace(ports=SimpleNamespace(outputs=dict(a=1, b=2)), rows=rows)
        self.log = "001\n010\n111\nPASS\n"

    def test_unknown_and_first_edge(self):
        compare(self.case, self.log)
        with self.assertRaisesRegex(ValueError, "sample 1 after: a=x"):
            compare(self.case, "x" + self.log[1:])

    def test_first_mismatch(self):
        with self.assertRaisesRegex(ValueError, "sample 2 before: b=11"):
            compare(self.case, self.log.replace("010", "011").replace("111", "000"))

    def test_completion(self):
        for text in (self.log[:-5], self.log + "100\n", self.log.replace("111", "1110")):
            with self.subTest(text=text), self.assertRaises(ValueError):
                compare(self.case, text)
