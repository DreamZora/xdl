from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from .acceptance import HERE, REPORT, audit, read, verify_matrix


class Receipt(unittest.TestCase):
    def setUp(self):
        self.info = read(HERE / "build.json")
        self.data = read(REPORT)

    def test_language_and_devices(self):
        summary = audit(self.data, self.info)
        self.assertEqual(len(summary["language"]), 11)
        self.assertEqual(len(summary["timing_and_memory"]), 4)
        self.assertEqual(summary["edits"], list("ABCD"))

    def test_exact_release_matrix_and_all_executable_identities(self):
        matrix = read(HERE / "matrix.json")
        self.assertEqual(sum(verify_matrix(matrix, self.data, self.info).values()), 3048)
        for name in ("legacy", "forward", "word", "combined"):
            with self.subTest(name):
                swapped = dict(matrix, hashes={**matrix["hashes"], name: matrix["static"]})
                with self.assertRaisesRegex(ValueError, "different 1.0 matrix"):
                    verify_matrix(swapped, self.data, self.info)
        matrix["profiles"]["default"]["passed"] -= 1
        with self.assertRaisesRegex(ValueError, "different 1.0 matrix"):
            verify_matrix(matrix, self.data, self.info)

    def test_incomplete_kit_cannot_start_parallel_rebuild(self):
        launcher = HERE.parent / "stage83systems/matrix.sh"
        with TemporaryDirectory() as name:
            dist = Path(name)
            (dist / "kit").mkdir()
            out = dist / "matrix"
            for path in ("kit/xdl", "trial.tar.gz", "xdl-linux-x86_64.tar.gz", "report.json"):
                failure = subprocess.run(["sh", launcher, dist, out], cwd=dist,
                                         capture_output=True, text=True)
                self.assertEqual(failure.returncode, 2)
                self.assertIn("incomplete delivery:", failure.stderr)
                self.assertIn(path, failure.stderr)
                self.assertFalse(out.exists())
                (dist / path).write_bytes(b"partial")
            failure = subprocess.run(["sh", launcher, dist, out], cwd=dist,
                                     capture_output=True, text=True)
            self.assertEqual(failure.returncode, 2)
            self.assertIn("not executable", failure.stderr)
            self.assertFalse(out.exists())

    def test_partial_smoke_and_controls(self):
        self.data["quick"]["fpga"]["quick"] = False
        with self.assertRaisesRegex(ValueError, "smoke test"):
            audit(self.data, self.info)
        self.data["mismatch"].pop()
        with self.assertRaisesRegex(ValueError, "wrong-version"):
            audit(self.data, self.info)

    def test_mixed_smoke_runner_and_binary(self):
        quick = self.data["quick"]
        for case in ("mcu", "npu"):
            with self.subTest(case):
                revision = quick[case]["runner_revision"]
                quick[case]["runner_revision"] = "0" * 64
                with self.assertRaisesRegex(ValueError, "smoke runner"):
                    audit(self.data, self.info)
                quick[case]["runner_revision"] = revision
        quick["npu"]["tools"]["xdl"]["version"] = "xdl 1.0.0-rc.2"
        with self.assertRaisesRegex(ValueError, "smoke runner"):
            audit(self.data, self.info)

    def test_other_version_and_replaced_program(self):
        self.info["package"]["channel"] = "release-candidate"
        with self.assertRaisesRegex(ValueError, "channel"):
            audit(self.data, self.info)
        self.info["package"]["channel"] = "stable"
        self.data["f45"]["binaries"]["orc"] = self.info["programs"]["static"]
        with self.assertRaisesRegex(ValueError, "receipt"):
            audit(self.data, self.info)
