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
                        row.replace("稳定", "试用")):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                contracts(source.replace(row, changed))
        with self.assertRaises(ValueError):
            contracts(source.replace("试用，补", "稳定，补", 1))

    def test_implementation_identity(self):
        text = stored.material("queue-lib")["Stored.xum"]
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

    def test_explicit_candidate_version(self):
        rc = "1.0.0-rc.1"
        self.assertEqual(recheck.versions(rc), dict(compiler="xdl "+rc, orc="xdl "+rc, baseline="xdl 0.6.0"))
        for suite in ("stage13", "stage22", "round3.batches"):
            report = json.loads(recheck.archive(suite).read_bytes())
            if suite == "round3.batches":
                stamps = dict(compiler=report["binaries"]["interpreter"], orc=report["binaries"]["orc"])
                key = "xdl"
            else:
                stamps = report["tools"]
                key = "version"
            with self.assertRaises(ValueError):
                recheck.verify(suite, report, stamps, rc)
            report["tools"][key] = "xdl " + rc
            recheck.verify(suite, report, stamps, rc)
            with self.assertRaises(ValueError):
                recheck.verify(suite, report, stamps)
            report["cases" if suite != "round3.batches" else "versions"].popitem()
            with self.assertRaises(ValueError):
                recheck.verify(suite, report, stamps, rc)
