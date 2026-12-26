"""Offline checks rebuild the two independent references without a compiler."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...stage8b.simulation.trace import stimuli
from .fixtures import ROOT, coverage, faults, mixed, sources, storage
from .observe import references


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads(Path(__file__).with_name("results.json").read_text())

    def test_frozen_sources_events_and_faults(self):
        self.assertFalse(self.report["quick"])
        self.assertEqual(self.report["cases"].keys(), {"storage", "mixed"})
        for fixture in (storage, mixed):
            item = self.report["cases"][fixture.__name__]
            with TemporaryDirectory() as tmp:
                # The first command argument is discarded. No executable is invoked.
                cmd, rows, widths = fixture(Path(tmp), Path(__file__))
                self.assertEqual(sources(Path(tmp)), item["sources"])
            self.assertEqual(cmd[1:] + ["--events", "events.jsonl", "--batch-size", "31"],
                             item["args"])
            self.assertEqual(widths, item["widths"])
            self.assertEqual(sha256(stimuli(rows).encode()).hexdigest(), item["input_sha256"])
            ref = references(rows, widths)
            digest = sha256(json.dumps(ref, sort_keys=True).encode()).hexdigest()
            self.assertEqual(digest, item["reference_sha256"])
            self.assertEqual(item["events"], len(ref))
            self.assertEqual(item["unscored"], 1)
            self.assertEqual(item["words"], coverage(ref, widths))
            cases = list(faults(fixture.__name__, ref))
            self.assertEqual(item["faults"].keys(), {c[0] for c in cases})
            for fault, event, pin, replacement, masks, hit in cases:
                result = item["faults"][fault]
                self.assertEqual(result["replacement"], replacement)
                self.assertEqual(bool(result["plain"]), hit)
                self.assertEqual(bool(result["bits"]), masks is not None)
                for key in ("plain", "bits"):
                    diff = result[key]
                    if diff:
                        self.assertEqual((diff["event"], diff["pin"]), (event, pin))
                        self.assertEqual(diff["phase"], "before" if event % 2 else "after")
                        self.assertEqual(diff["sample"], (event + 1) // 2)
                if masks is not None:
                    self.assertEqual(result["bits"]["expected"], ref[event - 1][pin])
                    self.assertEqual(result["bits"]["actual"], replacement)
                    self.assertEqual(tuple(result["bits"][k] for k in ("lost", "gained", "changed")),
                                     masks)
        prev = json.loads((ROOT / "stage8b/simulation/results.json").read_text())
        self.assertEqual(self.report["cases"]["storage"]["outputs"]["bits"]["sha256"],
                         prev["configs"]["read_new_W8_D3"]["known_bits_sha256"])

    def test_pairs_and_timing_boundaries(self):
        for item in self.report["cases"].values():
            self.assertEqual(len(item["samples"]), 101)
            for i, pair in enumerate(item["samples"]):
                self.assertEqual(pair["first"], ("plain", "bits")[i % 2])
                for mode in ("plain", "bits"):
                    t = pair[mode]
                    self.assertEqual(t["checked_ns"], t["cli_ns"] + t["check_ns"])
                    self.assertGreater(t["pipe_ns"], 0)
                    self.assertGreater(min(t.values()), 0)
