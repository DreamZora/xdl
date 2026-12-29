"""The archived comparison must continue to reject incomplete or mixed evidence."""
from copy import deepcopy
import unittest

from . import BUILD, HERE, read, review


class Migration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = read(BUILD)
        cls.report = read(HERE / "results.json")

    def test_real_installations(self):
        data = review(self.report, self.build)
        self.assertEqual(data["signatures"], 45)
        self.assertEqual(data["checked_per_engine"], 74_496)
        self.assertEqual(data["lsp_cases"], 12)

    def test_rc2_cannot_stand_in_for_stable(self):
        for key, bad in (("channel", "release-candidate"), ("version", "1.0.0-rc.2"),
                         ("compiler", self.report["migration"]["kits"]["old"]["compiler"])):
            receipt = deepcopy(self.build)
            receipt["package"][key] = bad
            with self.subTest(key=key), self.assertRaises(ValueError):
                review(self.report, receipt)

    def test_stale_cache_or_cross_version_replay(self):
        for phase, key, bad in (("upgrade", "cache", "reused"), ("rollback", "cache", "rebuilt"),
                                ("upgrade", "previous", "reproduced"), ("rollback", "previous", "none")):
            result = deepcopy(self.report)
            result["migration"]["phases"][phase][key] = bad
            with self.subTest(phase=phase, key=key), self.assertRaises(ValueError):
                review(result, self.build)

    def test_missing_protocol_or_recovery(self):
        for path in ("migration.observations.lock", "migration.observations.language.outputs.netmap",
                     "migration.peers.rollback", "migration.observations.tools.timeout",
                     "editor.new.runs.old", "locks.new.unused_fault.default-hot",
                     "points.XNarrow-13.traces.orc"):
            result = deepcopy(self.report)
            entry = result
            *parents, key = path.split(".")
            for parent in parents:
                entry = entry[parent]
            del entry[key]
            with self.subTest(path=path), self.assertRaises(ValueError):
                review(result, self.build)
