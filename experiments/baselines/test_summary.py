from contextlib import redirect_stdout
import io
import json
import unittest

from .summary import ROOT, verify


class ArchiveTests(unittest.TestCase):
    def test_rejects_stale_or_partial_results(self):
        directory = ROOT / "docs/measurements"
        report, cost = (json.loads((directory / path).read_text())
                        for path in ("fir.json", "fir-cost.json"))
        with redirect_stdout(io.StringIO()):
            verify("fir", report, cost)
        for obj, field, bad in (
            (report["design"], "vectors_sha256", "0"*64),
            (report, "paths", 9),
            (cost["times_ns"]["fault"], "warm", [1]),
            (cost["schedule"]["repair"], "rebuilt", []),
            (cost["cold"]["sv"], "bytes", 0),
            (next(iter(report["faults"].values())), "first_difference", []),
        ):
            with self.subTest(field=field):
                value = obj[field]
                obj[field] = bad
                with self.assertRaises(ValueError):
                    verify("fir", report, cost)
                obj[field] = value
