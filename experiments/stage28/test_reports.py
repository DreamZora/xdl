"""A quick CPU run, a changed tool identity or a stale payload must never pass."""
import json
from pathlib import Path
import tempfile
import unittest

from experiments.stage19 import __main__ as earlier
from . import __main__ as combined


class Integrated(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.archive = json.loads(Path(__file__).with_name("results.json").read_bytes())
        self.programs = self.archive["programs"]
        (self.root / "current").mkdir()
        for name in earlier.CASES:
            value = earlier.expected(name, self.programs)
            (self.root / "current" / (name + ".json")).write_text(
                json.dumps(value, sort_keys=True, indent=2) + "\n")
        for name in combined.CASES:
            self.write(name, combined.expected(name, self.programs))

    def write(self, name, value):
        (self.root / (name + ".json")).write_text(json.dumps(value))

    def test_all_archive_digests(self):
        self.assertEqual(combined.verify(self.root, self.programs), self.archive)

    def test_requires_full_hardware(self):
        record = combined.expected("26full", self.programs)
        record["hardware"] = {}
        self.write("26full", record)
        with self.assertRaisesRegex(ValueError, "26full"):
            combined.verify(self.root, self.programs)

    def test_wrong_baseline_or_optional_engine(self):
        for role, report in (("old", "20a"), ("orc", "imports")):
            with self.subTest(role=role), self.assertRaisesRegex(ValueError, report):
                combined.verify(self.root, self.programs | {role: "0" * 64})

    def test_ambiguous_json_or_changed_cell_count(self):
        record = combined.expected("26full", self.programs)
        record["hardware"]["rtlil"]["new"]["cells"] -= 1
        self.write("26full", record)
        with self.assertRaisesRegex(ValueError, "26full"):
            combined.verify(self.root, self.programs)
        path = self.root / "21.json"
        path.write_text('{"compiler": "", ' + path.read_text()[1:])
        with self.assertRaisesRegex(ValueError, "duplicate field: compiler"):
            combined.verify(self.root, self.programs)
