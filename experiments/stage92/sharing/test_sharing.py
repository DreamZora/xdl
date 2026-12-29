"""Check archived scope and regenerate line maps without external programs."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xdl_tools.expand import expand

from . import HERE, POINTS, stimuli
from .hardware import FORMATS
from .layout import ROOTS, TEMPLATES, prepare, verify_map


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE / "results.json").read_text())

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
                    digest = verify_map(auto, suite, name)
                    for record in self.data[suite]:
                        self.assertEqual(record["maps"][name], digest)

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
                    self.assertEqual(result["stale"], [name for name, uses in TEMPLATES[suite].items()
                                                      if case in uses])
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
