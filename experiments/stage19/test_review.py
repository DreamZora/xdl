from hashlib import sha256
from pathlib import Path
import json
import tempfile
import unittest

from ..stage18.review import REPORTS, REVISION as HISTORICAL
from .__main__ import CASES, ROOT, bind, expected, verify


class Review(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.archive = json.loads((ROOT / "stage19/current.json").read_bytes())
        self.programs = self.archive["programs"]
        for name in CASES:
            value = expected(name, self.programs)
            self.write(name, value)

    def write(self, name, value):
        (self.folder / (name + ".json")).write_bytes(
            (json.dumps(value, sort_keys=True, indent=2) + "\n").encode())

    def test_current_evidence(self):
        self.assertEqual(len(CASES), 6)
        self.assertEqual(verify(self.folder, self.programs), self.archive)

    def test_separate_historical_reports_use_same_programs(self):
        archive = json.loads((ROOT / "stage19/historical.json").read_bytes())
        self.assertEqual(archive["programs"], self.programs)
        reports = {}
        for stage, slots in REPORTS.items():
            archive_name = "stage18/n4b" if stage == "n4b/hardware" else stage + "/results"
            data = bind(HISTORICAL, archive_name, slots, self.programs)
            raw = json.dumps(data, sort_keys=True, indent=2) + "\n"
            reports[stage] = sha256(raw.encode()).hexdigest()
        self.assertEqual(reports, archive["reports"])

    def test_refuse_a_different_executable(self):
        with self.assertRaisesRegex(ValueError, "imports"):
            verify(self.folder, dict(self.programs, orc=self.programs["default"]))

    def test_refuse_a_changed_prewrite_result(self):
        data = expected("ram", self.programs)
        self.assertEqual(data["bit"]["empty"]["after"]["bits"], "000000")
        data["bit"]["empty"]["after"]["bits"] = "xxxxx0"
        self.write("ram", data)
        with self.assertRaisesRegex(ValueError, "ram"):
            verify(self.folder, self.programs)

    def test_refuse_previous_profiles(self):
        for name in ("stage12c", "stage13", "stage17"):
            old = json.loads((ROOT / name / "results.json").read_bytes())
            current = expected(name, self.programs)
            key = {"stage12c": "compilers", "stage13": "tools", "stage17": "compiler"}[name]
            old[key] = current[key]
            self.write(name, old)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                verify(self.folder, self.programs)
            self.write(name, current)
