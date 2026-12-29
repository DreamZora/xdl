import json
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from shutil import copytree

from . import HERE, ROOT, files, inventory


class Catalog(unittest.TestCase):
    def test_all_decisions_and_signatures(self):
        actual = json.loads((HERE / "catalog.json").read_bytes())["components"]
        expected = inventory()
        signatures = json.loads((HERE.parent / "stage75/results.json").read_bytes())["public"]["signatures"]
        self.assertEqual(actual.keys(), expected.keys())
        for name, item in actual.items():
            with self.subTest(name=name):
                self.assertEqual(item.pop("signature"), signatures[name])
                self.assertTrue(all(type(n) is int and n > 0 for n in item.pop("cells").values()))
                self.assertEqual(item, expected[name])

    def test_stable_scope(self):
        scopes = {k: v["scope"] for k, v in inventory().items() if v["decision"] == "retain"}
        self.assertEqual(scopes, {
            "std.flow.XStored": [{"W": w} for w in range(1, 17)],
            "std.numeric.XExtend": [{"W": 8, "E": 3}, {"W": 16, "E": 3}],
            "std.numeric.XNarrow": [{"W": 9, "N": 8}, {"W": 13, "N": 8}],
        })

    def test_mutated_private_helper_rejected(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            copytree(ROOT / "stdlib", root / "stdlib")
            self.assertEqual(len(files(root)), 14)
            (root / "stdlib/std/XPad64.xdl").write_text("// stale")
            with self.assertRaisesRegex(ValueError, "changed stdlib"):
                files(root)

    def test_neither_post_split_tree_can_replace_the_original_kit(self):
        self.assertEqual(len(files(ROOT)), 14)
        for root in (HERE.parents[1], HERE.parent):
            with self.subTest(root=root), self.assertRaisesRegex(ValueError, "changed stdlib"):
                files(root)
