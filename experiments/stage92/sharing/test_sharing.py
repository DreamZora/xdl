"""Check archived scope and regenerate line maps without external programs."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from experiments.evidence import snapshot
from ..shared_tool import expand

from . import HERE, POINTS, stimuli
from .hardware import FORMATS
from .layout import ROOTS, TEMPLATES, prepare, verify_map


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE / "results.json").read_text())

    def test_archived_maps(self):
        # Source-map digests include paths. Replay the archived generator and
        # fixtures together; a new .xum map cannot match a historical digest.
        revision = "98676dbb6c78dc4c08f908736ea1aefe818dafca1b3e1148d3411da24340c995"
        with snapshot(revision, "experiments/stage91/composition", "experiments/stage92/shared_tool",
                      "experiments/stage92/sharing", "xdl_tools") as tree:
            self.assertEqual(self.data, json.loads((tree / "experiments/stage92/sharing/results.json").read_text()))
            subprocess.run([sys.executable, "-BE", "-m", "unittest", "-q",
                            "experiments.stage92.sharing.test_sharing.Evidence.test_origins_and_bytes"],
                           cwd=tree, check=True)

    def test_origins_and_bytes(self):
        for suite, files in TEMPLATES.items():
            with TemporaryDirectory() as tmp:
                hand, auto = Path(tmp) / "hand", Path(tmp) / "auto"
                prepare(hand, suite, False)
                prepare(auto, suite, True)
                roots = [auto / folder for folder in ("decls", *ROOTS[suite])]
                for name in files:
                    result = expand(auto / (name + ".in"), {}, root=auto, library_roots=roots)
                    self.assertEqual(result.text.encode(), (hand / name).read_bytes())
                    (auto / name).write_bytes(result.text.encode())
                    (auto / (name + ".json")).write_text(result.sidecar(Path(name).name))
                    verify_map(auto, suite, name)

    def test_artifact_scope_and_invalidation(self):
        for suite, points in POINTS.items():
            self.assertEqual([r["params"] for r in self.data[suite]], points)
            for row in self.data[suite]:
                self.assertEqual(row["bad"]["code"], "E_NAME")
                self.assertEqual(len(set(row["bad"]["sites"])), 2)
                base = row["base"]
                expected = 5 if suite == "pipe" else 3
                self.assertEqual(len(base["rebuilt"]), expected)
                cases = ("base", "word", "link") if suite == "pipe" else ("base", "range")
                for case in cases:
                    result = row[case]
                    self.assertEqual(result["formats"], list(FORMATS))
                    self.assertEqual(set(result["artifacts"]), set(FORMATS) | {"signature", "netmap", "ir"})
                    self.assertEqual(result["rows"], len(list(stimuli(suite, row["params"]))))
                    self.assertCountEqual(result["warm"], base["rebuilt"])
                    self.assertCountEqual(result["rebuilt"] + result["reused"], base["rebuilt"])
                    reused = [n for n in base["rebuilt"] if case == "link" and "Register" in n]
                    self.assertCountEqual(result["reused"], reused)
                    if case == "base":
                        continue
                    self.assertCountEqual(result["restore_rebuilt"], result["rebuilt"])
                    self.assertEqual(result["stale"], [str(Path(name).with_suffix(".xdl"))
                                                       for name, uses in TEMPLATES[suite].items() if case in uses])
                    self.assertEqual(result["trace"] == base["trace"], case != "range")

    def test_partial_edit(self):
        for row in self.data["pipe"]:
            self.assertFalse(row["partial"]["elaborates"])
            self.assertEqual(row["partial"]["code"], "E_TYPE")
            self.assertNotEqual(row["link"]["data_valid_order"], row["base"]["data_valid_order"])
        for row, count in zip(self.data["monitor"], (6, 288, 126)):
            partial = row["partial"]
            self.assertTrue(partial["elaborates"])
            self.assertEqual((partial["code"], partial["first"]), ("E_MISMATCH", 1))
            self.assertEqual(partial["differences"], count)
