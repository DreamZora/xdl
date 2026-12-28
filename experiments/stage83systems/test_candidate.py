"""Recompute the frozen RC2 evidence, including missed transactions and first errors."""
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from ..stage72 import digest, encode
from . import HERE, audit, check_npu, read

RECORDS = HERE/"rc2"
JOINT = "fae12b653c2c06a9489a1cc00e228d764d26b57e2249869f4fd725a34c305de5"


class Candidate(unittest.TestCase):
    def test_frozen_results(self):
        joint = RECORDS/"joint.json"
        self.assertEqual(digest(joint.read_bytes()), JOINT)
        self.assertEqual(audit(RECORDS), read(joint))

    def test_project_event_lost_despite_same_result(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy(RECORDS/"npu/raw.json.gz", root)
            actual = read(RECORDS/"npu/results.json")
            actual["projects"]["irq_retry"]["attempts"][0]["response"] -= 1
            (root/"results.json").write_bytes(encode(actual))
            with self.assertRaisesRegex(ValueError, "response"):
                check_npu(root, actual["tools"]["xdl"])

    def test_shortened_matrix(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)/"evidence"
            shutil.copytree(RECORDS, root)
            path = root/"matrix/results.json"
            row = read(path)
            row["profiles"]["jit"]["rerun"] -= 1
            path.write_bytes(encode(row))
            with self.assertRaisesRegex(ValueError, "long tests"):
                audit(root)
