import unittest

from .acceptance import HERE, REPORT, audit, read


class Receipt(unittest.TestCase):
    def setUp(self):
        self.info = read(HERE / "build.json")
        self.data = read(REPORT)

    def test_language_and_devices(self):
        summary = audit(self.data, self.info)
        self.assertEqual(len(summary["language"]), 11)
        self.assertEqual(len(summary["timing_and_memory"]), 4)
        self.assertEqual(summary["edits"], list("ABCD"))

    def test_partial_smoke_and_controls(self):
        self.data["quick"]["fpga"]["quick"] = False
        with self.assertRaisesRegex(ValueError, "smoke test"):
            audit(self.data, self.info)
        self.data["mismatch"].pop()
        with self.assertRaisesRegex(ValueError, "wrong-version"):
            audit(self.data, self.info)

    def test_other_version_and_replaced_program(self):
        self.info["package"]["channel"] = "release-candidate"
        with self.assertRaisesRegex(ValueError, "channel"):
            audit(self.data, self.info)
        self.info["package"]["channel"] = "stable"
        self.data["f45"]["binaries"]["orc"] = self.info["programs"]["static"]
        with self.assertRaisesRegex(ValueError, "receipt"):
            audit(self.data, self.info)
