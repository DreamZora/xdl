"""Check the archived comparisons without relying on a locally built compiler."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.replay import pack
from ..stage5.runner import edit
from ..stage7d.measure import digest
from . import DUT, HERE, SOURCES, export, reference
from .__main__ import FAULTS, previous


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.events, cls.stats = reference()
        cls.report = json.loads((HERE / "results.json").read_bytes())
        cls.cases = cls.report["cases"]

    def test_tickets(self):
        transfers = self.stats.copy()
        encoded = "".join(json.dumps(t)+"\n" for t in transfers.pop("tickets")).encode()
        self.assertEqual(self.report["tickets_sha256"], sha256(encoded).hexdigest())
        self.assertEqual(self.report["events"], len(self.events))
        self.assertEqual(self.report["transfers"], transfers)

    def test_expected_outputs(self):
        for name, events, accepts, deliveries, key in [
            ("original", self.events, 222, 222, "vectors_sha256"),
            ("legacy", previous(), 168, 149, "legacy_sha256"),
        ]:
            with TemporaryDirectory() as tmp:
                work = Path(tmp)
                export(work, events)
                self.assertEqual(self.report[key], digest(work / "vectors.jsonl"))
                if name == "original":
                    self.assertEqual(self.report["contract_sha256"], digest(work / "contract.json"))
            case = self.cases[name]
            samples = "".join(pack(row, DUT.outputs, True) for _, row in events)
            self.assertEqual(case["samples_sha256"], sha256(samples.encode()).hexdigest())
            self.assertEqual(case["handshakes"], dict(accepts=accepts, deliveries=deliveries))
            self.assertEqual(case["events"], len(events))
            self.assertEqual(case["errors"], 0)
            self.assertIsNone(case["first"])

    def test_implementations(self):
        self.assertEqual(self.report["direct_crossing"], "E_CDC")
        self.assertEqual(self.cases.keys(), {"original", "legacy", *FAULTS})
        self.assertEqual(len({case["samples_sha256"] for case in self.cases.values()}), len(self.cases))
        self.assertEqual(self.cases["legacy"]["files"], self.cases["original"]["files"])
        for name, case in self.cases.items():
            self.assertEqual(case["files"].keys(), {"v", "sv", "rtlil", "gates"})
            for files in case["files"].values():
                self.assertEqual(files.keys(), {"raw", "synthesized"})
                for fingerprint in files.values():
                    self.assertRegex(fingerprint, r"^[0-9a-f]{64}$")
            self.assertEqual(case["sources"].keys(), {s.name for s in SOURCES})
            for source in SOURCES:
                body = source.read_text()
                if name in FAULTS and FAULTS[name][0] == source.name:
                    body = edit(body, *FAULTS[name][1:])
                self.assertEqual(case["sources"][source.name], sha256(body.encode()).hexdigest())

    def test_first_differences(self):
        for name, n, errors, accepts, deliveries, diff in [
            ("lose_retry", 3114, 4501, 267, 267, dict(ready=1, tx_busy=0)),
            ("early_resume", 282, 16205, 250, 250, dict(rx_busy=0)),
            ("push_paused", 3070, 9456, 205, 252, dict(queued=1)),
            ("pop_paused", 638, 19502, 313, 209, dict(queued=0)),
            ("take_paused", 1494, 10627, 257, 207, dict(pending=0)),
            ("repeat", 26, 25206, 206, 1132, dict(pending=1)),
        ]:
            expected = self.events[n-1][1]
            actual = dict(expected, **diff)
            case = self.cases[name]
            self.assertNotEqual(expected, actual)
            self.assertEqual(case["first"], dict(event=n, expected=expected, actual=actual))
            self.assertEqual(case["events"], len(self.events))
            self.assertEqual(case["errors"], errors)
            self.assertEqual(case["handshakes"], dict(accepts=accepts, deliveries=deliveries))
