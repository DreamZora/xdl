import json
import unittest

from .archive import ARCHIVE, HERE, recovery, review


class Installed(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(ARCHIVE.read_bytes())

    def test_public_results(self):
        self.assertEqual(len(set(review(self.data).values())), 3)

    def test_reject_previous_program(self):
        tools = self.data["library"]["programs"]
        tools["compiler"] = tools["baseline"]
        with self.assertRaisesRegex(ValueError, "wrong build"):
            review(self.data)

    def test_reject_missing_coverage(self):
        for key in ("boundaries", "numeric", "cross", "library"):
            with self.subTest(group=key):
                broken = dict(self.data, **{key: self.data[key].copy()})
                del broken[key][next(k for k in broken[key] if k != "programs")]
                with self.assertRaises(ValueError):
                    review(broken)

    def test_timeout_must_preserve_all_suite_digests(self):
        record = json.loads((HERE / "timeout.json").read_bytes())
        stamps = review(self.data)
        recovery(record, stamps)
        for key in ("log", "initial", "stage46h", "stage48e"):
            with self.subTest(key=key):
                broken = dict(record, suites=dict(record["suites"]))
                del (broken if key in record else broken["suites"])[key]
                with self.assertRaisesRegex(ValueError, "different first failure"):
                    recovery(broken, stamps)
