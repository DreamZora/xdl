"""Check instrumentation guards and report validation without compiling."""
import json
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest

from . import ANCHORS, ROOT, build, instrument
from .verify import KEYS, timings


class Probe(unittest.TestCase):
    def test_anchors_and_missing_or_duplicated_location(self):
        original = (ROOT / "src/project.rs").read_text()
        copy = instrument(original)
        for i, anchor in enumerate(ANCHORS):
            self.assertEqual(copy.count(f"Scope74::start({i})"), 1)
            for text in (original.replace(anchor, ""), original + anchor):
                with self.assertRaisesRegex(ValueError, "unique probe location"):
                    instrument(text)

    def test_refuse_existing_destination(self):
        with TemporaryDirectory() as tmp:
            with self.assertRaises(FileExistsError):
                build(ROOT, Path(tmp))
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_complete_nonoverlapping_subintervals(self):
        good = dict(dict.fromkeys(KEYS, 2), build_ns=9)
        self.assertEqual(timings(json.dumps(good)), good)
        partial = good.copy()
        partial.pop("specialize_ns")
        for record in (partial, dict(good, read_ns=0), dict(good, check_ns=True),
                       dict(good, graph_ns=7), dict(good, graph_ns=-1)):
            with self.assertRaises(ValueError):
                timings(json.dumps(record))
