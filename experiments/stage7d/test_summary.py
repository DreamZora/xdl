"""Reject partial or mismatched performance inventories before reporting medians."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .cases import EXTENDED
from .summary import read, summarize


class Inventory(unittest.TestCase):
    def test_cross_suite_and_partial_run(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "replay.json").write_text(
                json.dumps(dict(compiler="same", suite="extended", rounds=7)))
            (root / "profile.json").write_text(json.dumps(dict(compiler="same")))
            for suite in ("base", "extended"):
                with self.assertRaisesRegex(ValueError, "inconsistent suite"):
                    summarize(root, suite)
            (root / "profile.json").write_text(json.dumps(dict(compiler="same", suite="extended")))
            (root / "replay.csv").write_text("case,round,engine\npipe,1,rust\n")
            with self.assertRaisesRegex(ValueError, "inventory"):
                summarize(root, "extended")

    def test_detect_duplicated_round_and_changed_reference(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "profile.csv"
            n, digest = EXTENDED["pipe"]
            first = f"case,round,samples,vector_sha256\npipe,1,{n},{digest}\n"
            for second, reason in ((f"pipe,1,{n},{digest}", "duplicate rounds"),
                                   (f"pipe,2,{n},different", "changed reference")):
                path.write_text(first + second + "\n")
                with self.assertRaisesRegex(ValueError, reason):
                    read(path, ("case",), [("pipe",)], 2, EXTENDED)
