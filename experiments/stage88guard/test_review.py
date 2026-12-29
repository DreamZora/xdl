"""Check the paired failures, approvals, recovery and CLI first-error evidence."""
from copy import deepcopy
import unittest

from ..stage82delivery import read
from . import HERE
from .extra import validate
from .review import check_tests, inspect


class Evidence(unittest.TestCase):
    root = HERE / "results"

    @classmethod
    def setUpClass(cls):
        cls.rust = read(cls.root / "rust.json.gz")

    def test_complete(self):
        self.assertEqual(inspect(self.root), dict(before_panics=32, after_rejected=32,
                                                 after_recovered=32, tests=492, ignored=10,
                                                 rows=91, matrix=167))

    def test_missing_original_failure(self):
        for fragment in ("panics=32", "unwrap_err()", "generated trace row must match its schema"):
            record = deepcopy(self.rust)
            case = record["cases"]["A"]
            case["output"] = case["output"].replace(fragment, "missing", 1)
            with self.subTest(fragment=fragment), self.assertRaisesRegex(ValueError, "original failure"):
                check_tests(record)

    def test_no_unobserved_recovery(self):
        for fragment in ("panics=0", "rejected=32", "recovered=32"):
            record = deepcopy(self.rust)
            case = record["cases"]["B"]
            case["output"] = case["output"].replace(fragment, "missing", 1)
            with self.subTest(fragment=fragment), self.assertRaisesRegex(ValueError, "guard failed"):
                check_tests(record)

    def test_test_injection_identity(self):
        record = deepcopy(self.rust)
        record["cases"]["A"]["source"] = record["cases"]["B"]["source"]
        with self.assertRaisesRegex(ValueError, "wrong test code"):
            check_tests(record)

    def test_changed_cli_priority(self):
        for label in ("rows", "matrix"):
            data = read(self.root / "extra.json.gz")
            if label == "rows":
                data["rows"]["gates/cells/packed"]["reply"][0] = 0
            else:
                data["matrix"]["X"]["rows"]["syntax"]["replies"][1][2] = "wrong"
            with self.subTest(label=label), self.assertRaises(ValueError):
                validate(data)
