"""Historical inputs are immutable, exact, and independent of the caller's cwd."""
import unittest

from .evidence import read_bytes, read_json, snapshot

# First published 71b observation; this tree used ice40.ram 1.1.0.
REV = "5d1e34eb1367dcfc8070c610e3a9ccc8b77acad8d8552bd03c93383b9e7f333e"
PACKAGE = "extensions/ice40/ram/package.toml"
REPORT = "experiments/stage60ram/results.json"


class Evidence(unittest.TestCase):
    def test_replay_is_private_and_uses_one_revision(self):
        with snapshot(REV, PACKAGE, REPORT) as tree:
            self.assertFalse((tree / "examples").exists())
            self.assertEqual((tree / PACKAGE).read_bytes(), read_bytes(REV, PACKAGE))
            self.assertIn(b'version = "1.1.0"', (tree / PACKAGE).read_bytes())
            (tree / REPORT).write_text("{}")
            report = read_json(REV, REPORT)
            self.assertEqual(report["cases"]["normal"]["mismatches"], 0)
            report["cases"].clear()
            self.assertIn("MASK", read_json(REV, REPORT)["cases"])
        self.assertFalse(tree.exists())

    def test_no_fallback_to_live_files_or_moving_refs(self):
        with self.assertRaisesRegex(ValueError, "full Git commit"):
            read_bytes("HEAD", REPORT)
        for path in ("../results.json", "/results.json"):
            with self.assertRaisesRegex(ValueError, "relative path"):
                read_bytes(REV, path)
        with self.assertRaisesRegex(RuntimeError, "experiments/evidence.py"):
            read_bytes(REV, "experiments/evidence.py")
        with self.assertRaisesRegex(RuntimeError, "check Git history"):
            with snapshot("0" * 64, REPORT):
                self.fail("missing revision unexpectedly resolved")
