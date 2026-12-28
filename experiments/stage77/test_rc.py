"""Recheck the pinned rc.1 report set without a build tree or EDA tools."""
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ..stage72 import digest, encode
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

    @patch("subprocess.check_output", side_effect=AssertionError("archive invoked a tool"))
    def test_archive(self, _):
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

    def test_bad_matrix_evidence(self):
        original = json.loads(self.matrix.read_bytes())
        rerun = original["rerun"]
        bad = [
            ("rerun", None), ("rerun", [*rerun[:-1], rerun[0]]),
            ("aliases", {str(i): 0 for i in range(9)}), ("aliases.product", 0),
            ("aliases.product", True), ("profiles.default.passed", 1),
            ("product", {}), ("product.samples", 1), ("product.trace", "1"*64),
            ("product.inputs", "1"*64), ("product.sources", {}),
            ("lock", "0"*64), ("acceptance", 1), ("quick", True),
            ("python.groups", []), ("installed_python.groups", [1]*6),
            ("hashes.jit", "1"*64), ("hashes.forward", "1"*64),
            ("hashes.legacy", None), ("hashes.word", original["hashes"]["default"]),
            ("revision", "HEAD"), ("version", "0.6.0"),
        ]
        for key, value in bad:
            with self.subTest(key=key, value=value):
                row = json.loads(self.matrix.read_bytes())
                parent = row
                for name in key.split(".")[:-1]:
                    parent = parent[name]
                leaf = key.split(".")[-1]
                if value is None:
                    del parent[leaf]
                else:
                    parent[leaf] = value
                with self.assertRaises(ValueError):
                    check_matrix(self.meta, self.record["reports"]["f45"], row)

    def test_consistent_but_wrong_python_inventory(self):
        matrix = json.loads(self.matrix.read_bytes())
        for key in ("python", "installed_python"):
            matrix[key]["module_list_sha256"] = "1"*64
        with self.assertRaisesRegex(ValueError, "Python"):
            check_matrix(self.meta, self.record["reports"]["f45"], matrix)

    def test_rehashed_cross_report(self):
        for group in ("manifest", "binaries", "summaries", "hardware", "quick"):
            with self.subTest(group=group):
                matrix = json.loads(self.matrix.read_bytes())
                cross = json.loads((ARCHIVE / "f45.json").read_bytes())
                if group == "manifest":
                    cross[group]["lock_sha256"] = "1"*64
                elif group == "binaries":
                    cross[group]["orc"] = "1"*64
                elif group == "summaries":
                    cross[group]["orc"]["checked"] -= 1
                elif group == "hardware":
                    del cross[group]["rtlil/synth"]
                else:
                    cross["quick"] = True
                raw = encode(cross)
                matrix["cross"] = digest(raw)
                with self.assertRaisesRegex(ValueError, "F45"):
                    check_matrix(self.meta, digest(raw), matrix, f45=raw)

    def test_later_candidate_can_add_coverage(self):
        matrix = json.loads(self.matrix.read_bytes())
        cross = json.loads((ARCHIVE / "f45.json").read_bytes())
        meta = dict(self.meta, commit="a"*64, version="1.0.0-rc.2")
        matrix.update(revision=meta["commit"], version=meta["version"])
        cross["commit"] = meta["commit"]
        cross["manifest"].update(commit=meta["commit"], version=meta["version"])
        raw = encode(cross)
        matrix["cross"] = digest(raw)
        matrix["profiles"]["legacy"]["passed"] += 1
        matrix["aliases"]["product"] += 1
        matrix["acceptance"] += 1
        for key in ("python", "installed_python"):
            matrix[key]["passed"] += 1
            matrix[key]["groups"][0] += 1
        suite = matrix["python"]
        evidence = (set(matrix["aliases"]), suite["modules"], suite["module_list_sha256"],
                    matrix["product"]["sources"])
        with patch("experiments.stage77.matrix.inventory", return_value=evidence) as resolve:
            check_matrix(meta, digest(raw), matrix, f45=raw)
            self.assertEqual(resolve.call_args.args[0], meta["commit"])
            matrix["product"]["sources"] = {}
            with self.assertRaisesRegex(ValueError, "product"):
                check_matrix(meta, digest(raw), matrix, f45=raw)
