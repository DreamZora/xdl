"""Offline cross-check. A missing path is not a pass."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import unittest

from ..stage7d.measure import digest
from . import FORMATS, designs
from .bench import compare
from .oracle import workload
from .simulation import EVENT, FAULTS, INVALID


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = json.loads(Path(__file__).with_name("results.json").read_text())

    def test_inputs(self):
        self.assertEqual(self.results["mode"], "full")
        totals = Counter()
        self.assertEqual(set(self.results["cases"]), {d.name for d in designs()})
        for d in designs():
            value = self.results["cases"][d.name]
            events, report = workload(d)
            for key in report:
                self.assertEqual(value[key], report[key])
            totals.update(events=len(events))
            totals.update(report["totals"])
            h = sha256()
            for pins, expected in events:
                h.update((json.dumps(dict(inputs=pins, expect=expected), separators=(",", ":"))+"\n").encode())
            self.assertEqual(h.hexdigest(), value["interpreter"]["events_sha256"])
            for engine in ("implicit", "orc"):
                self.assertIn(": E_TARGET:", value["interpreter"][engine])
            hw = value["hardware"]
            self.assertEqual(hw["sources"], {s.with_suffix(".xdl").name: digest(s) for s in d.sources})
            self.assertEqual(set(hw["checks"]), set(FORMATS))
            self.assertEqual(set(hw["outputs"]), set(FORMATS))
            self.assertEqual(len({v["mapped_async"] for v in hw["checks"].values()}), 1)
        self.assertEqual(dict(totals), self.results["totals"])

    def test_negatives(self):
        self.assertEqual(set(self.results["invalid"]), set(INVALID))
        for key, (_, _, code, *_) in INVALID.items():
            self.assertIn(f": {code}:", self.results["invalid"][key])
        self.assertEqual(set(self.results["faults"]), set(FAULTS))
        for key, (design, file, before, after, fault) in FAULTS.items():
            case = self.results["faults"][key]
            self.assertEqual((case["project"], case["file"], case["before"], case["after"]),
                             (design.name, Path(file).with_suffix(".xdl").name, before, after))
            n, name, want, got = fault
            self.assertIn(f"E_MISMATCH: event {n} signal={name} expected={want} actual={got}",
                          case["interpreter"]["first"])
            self.assertEqual(case["hardware"]["checks"],
                             {fmt: dict(raw_first=list(fault), mapped_first=list(fault)) for fmt in FORMATS})

    def test_incomplete_or_unknown_trace(self):
        events = [({}, dict(ready_in=0, valid_out=0))]
        for bad in ("00", "00\n00\nPASS", "0x\nPASS", "0\nPASS"):
            with self.assertRaises(ValueError):
                compare(EVENT, events, bad)
        self.assertEqual(compare(EVENT, events, "01\nPASS\n"), (1, "valid_out", 0, 1))
