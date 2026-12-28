import tempfile
import unittest
from pathlib import Path

from .__main__ import BINDING, LONG, REJECTION, aliases, profile


def log(names, ignored=()):
    passed = [f"test {name} ... ok" for name in names]
    skipped = [f"test {name} ... ignored, explicitly rerun" for name in ignored]
    footer = f"test result: ok. {len(names)} passed; 0 failed; {len(ignored)} ignored;"
    return "\n".join(passed + skipped + [footer])


class TestAudit(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        (self.work / "legacy-tests.log").write_text(log([BINDING, REJECTION], LONG))
        (self.work / "legacy-more.log").write_text(log(LONG))
        (self.work / "legacy-clippy.log").write_text("Finished")

    def test_actual_ignored_names(self):
        self.assertEqual(profile(self.work, "legacy")["rerun"], 10)
        (self.work / "legacy-more.log").write_text(log((LONG - {"probe"}) | {"other"}))
        with self.assertRaisesRegex(ValueError, "long tests"):
            profile(self.work, "legacy")

    def test_missing_rejection(self):
        (self.work / "legacy-tests.log").write_text(log([BINDING], LONG))
        with self.assertRaisesRegex(ValueError, "binding"):
            profile(self.work, "legacy")

    def test_aliases_must_actually_run(self):
        features = {"experimental-reset-budgets": ["reset-budgets"]}
        with self.assertRaisesRegex(ValueError, "missing or stale"):
            aliases(self.work, features)
        path = self.work / "alias-reset-budgets.log"
        path.write_text(log([]))
        with self.assertRaises(ValueError):
            aliases(self.work, features)
        path.write_text(log(["clock"]))
        self.assertEqual(aliases(self.work, features), {"reset-budgets": 1})
