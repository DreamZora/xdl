"""Recheck the pinned rc.1 report set without a build tree or EDA tools."""
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage72 import digest
from .rc import check_matrix, reconcile

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "stage77/rc1"
FILES = {
    "f45.json": "stage77/rc1/f45.json",
    "mcu/results.json": "stage72mcu/candidate/results.json",
    "npu/results.json": "stage72npu/rc.json",
    "fpga/results.json": "stage72fpga/candidate/results.json",
    "scale.json": "stage72scale/rc.json",
    "perf/runs.json.gz": "stage74/rc/runs.json.gz",
    "perf/support.json.gz": "stage74/rc/support.json.gz",
    "upgrade/results.json": "stage76/results.json",
}
for name in ("v1", "v1-repeat"):
    for file in ("summary.json", "samples.json.gz"):
        FILES[f"{name}/{file}"] = f"stage74edits/{name.replace('v1', 'rc')}/{file}"


class CandidateReports(unittest.TestCase):
    def setUp(self):
        self.record = json.loads((ARCHIVE / "unified.json").read_bytes())
        self.meta = self.record["package"]
        self.matrix = ROOT / "stage77matrix/results.json"

    def test_archive(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            for path, source in FILES.items():
                (work / path).parent.mkdir(parents=True, exist_ok=True)
                (work / path).write_bytes((ROOT / source).read_bytes())
            for suite in ("banked", "edits", "forward", "language", "stdlib",
                          "timing/stage69", "timing/stage69multi"):
                name = "edit_trials" if suite == "edits" else suite.replace("/", "-")
                raw = gzip.decompress((ARCHIVE / f"{name}.json.gz").read_bytes())
                (work / suite).mkdir(parents=True)
                (work / suite / "results.json").write_bytes(raw)
            self.assertEqual(reconcile(work, self.meta, self.record["baseline"], self.matrix),
                             self.record)
            (work / "v1/samples.json.gz").write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "continuous edits"):
                reconcile(work, self.meta, self.record["baseline"], self.matrix)

    def test_release(self):
        release = json.loads((ARCHIVE / "release.json").read_bytes())
        for key in ("commit", "channel", "version"):
            self.assertEqual(release[key], self.meta[key])
        self.assertEqual(len(release["sha256"]) + 1, self.meta["files"])
        self.assertEqual(release["sha256"]["xdl"], self.meta["compiler"])
        self.assertEqual(release["trial_sha256"], self.meta["trial"])
        self.assertEqual(digest((ARCHIVE / "isolation.json").read_bytes()), self.meta["isolation"])
        self.assertEqual(digest((ARCHIVE / "dependencies.json").read_bytes()),
                         release["sha256"]["dependencies.json"])

    def test_incomplete_matrix(self):
        matrix = json.loads(self.matrix.read_bytes())
        matrix["profiles"]["default"]["rerun"] -= 1
        with self.assertRaisesRegex(ValueError, "long tests"):
            check_matrix(self.meta, self.record["reports"]["f45"], matrix)
