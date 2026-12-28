"""Offline checks for the admission rules, including deliberate evidence corruption."""

import json
from unittest import TestCase

from . import HERE, contracts, recheck, stored


class Contracts(TestCase):
    def test_complete(self):
        rows = contracts()
        self.assertEqual(len(rows), 45)
        self.assertEqual(set(suite for suite, _ in rows.values()),
                         set(recheck.SUITES) - {"stage46g", "stage62flow"})

    def test_missing_duplicate_width_and_unjustified_promotion(self):
        source = (HERE / "contracts.md").read_text()
        row, = (line for line in source.splitlines() if line.startswith("| `std.flow.XStored`"))
        for changed in ("", row+"\n"+row, row.replace("W: pos = 8", "W: pos = 9"),
                        row.replace("候选", "试用")):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                contracts(source.replace(row, changed))
        with self.assertRaises(ValueError):
            contracts(source.replace("试用，补", "候选，补", 1))

    def test_implementation_identity(self):
        text = stored.material("queue-lib")["Stored.xdl"]
        stored.check_identity(text)
        with self.assertRaises(ValueError):
            stored.check_identity(text.replace("ready & valid_in", "valid_in"))

    def test_stall_and_cancel(self):
        for width in range(1, 17):
            rows = stored.buffer(width).vectors
            self.assertEqual(stored.traffic(rows), dict(accepted=93, delivered=91, cancelled=2,
                                                       replaced=55, stalls=121))
            with self.assertRaises(ValueError):
                stored.traffic(rows[:3])

    def test_report_scope(self):
        suite = "stage46g"
        report = json.loads(recheck.archive(suite).read_bytes())
        stamps = {k: report[k] for k in ("compiler", "orc")}
        self.assertEqual(recheck.verify(suite, report, stamps)["rows"], 24)
        with self.assertRaises(ValueError):
            recheck.verify(suite, report, dict(stamps, compiler="a"*64))
        report["runs"]["AxiBridge.base"]["hardware"]["sv"]["combinational"] -= 1
        with self.assertRaises(ValueError):
            recheck.verify(suite, report, stamps)
