"""Verify the replay inputs, the independent trace and each real source edit."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.replay import pack
from ..stage5.runner import edit
from ..stage7d.measure import digest
from . import DUT, HERE, SOURCES, export, reference
from .__main__ import FAULTS


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.events, cls.stats = reference()
        cls.report = json.loads((HERE / "results.json").read_bytes())

    def test_exported_events(self):
        self.assertEqual(self.report["events"], len(self.events))
        self.assertEqual(self.report["transfers"], self.stats)
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            export(work, self.events)
            self.assertEqual(self.report["vectors_sha256"], digest(work / "vectors.jsonl"))
            self.assertEqual(self.report["contract_sha256"], digest(work / "contract.json"))
        original = self.report["cases"]["original"]
        samples = "".join(pack(state, DUT.outputs, True) for _, state in self.events)
        self.assertEqual(original["samples_sha256"], sha256(samples.encode()).hexdigest())
        self.assertEqual(original["errors"], 0)
        self.assertIsNone(original["first"])

    def test_source_and_faults(self):
        cases = self.report["cases"]
        self.assertEqual(self.report["direct_crossing"], "E_CDC")
        self.assertEqual(cases.keys(), {"original", *FAULTS})
        self.assertEqual(len({c["samples_sha256"] for c in cases.values()}), len(cases))
        for name, case in cases.items():
            self.assertEqual(case["files"].keys(), {"v", "sv", "rtlil", "gates"})
            for pair in case["files"].values():
                self.assertEqual(pair.keys(), {"raw", "synthesized"})
            self.assertEqual(case["sources"].keys(), {s.name for s in SOURCES})
            for source in SOURCES:
                text = source.read_text()
                if name != "original" and FAULTS[name][0] == source.name:
                    text = edit(text, *FAULTS[name][1:])
                self.assertEqual(case["sources"][source.name], sha256(text.encode()).hexdigest())
        for name, n, actual, errors in [
            ("empty_bypass", 14, "1001000010", 12775),
            ("replace_full", 98, "1010000111", 3767),
            ("double_count", 14, "1001000010", 12771),
            ("count_blocked", 26, "0010100011", 11043),
            ("drop_blocked", 54, "0010000011", 11399),
        ]:
            want = pack(self.events[n-1][1], DUT.outputs, True)
            self.assertEqual(cases[name]["first"], dict(event=n, actual=actual, expected=want))
            self.assertEqual(cases[name]["errors"], errors)

    def test_unsupported_one_sided_reset(self):
        from .reset import stimulus

        probe = json.loads((HERE / "reset.json").read_bytes())
        self.assertEqual(probe["sources"], self.report["cases"]["original"]["sources"])
        self.assertEqual(len(probe["trials"]), 6)
        for n in (1, 2):
            for side in ("both", "tx", "rx"):
                rows = list(stimulus(n, side))
                raw = "".join(json.dumps(dict(inputs=i)) + "\n" for i in rows)
                fault = side != "both" and n == 1
                edge = 35 if n == 1 else 65
                self.assertFalse(any(row["offer"] for row in rows[edge-2:]))
                self.assertEqual(probe["trials"][f"{side}-{n}.jsonl"], dict(
                    events=len(rows), reset=edge, sha256=sha256(raw.encode()).hexdigest(),
                    phantom_pending=41 if fault else None, phantom_delivery=44 if fault else None))
