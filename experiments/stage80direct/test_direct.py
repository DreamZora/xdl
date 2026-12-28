"""Keep a complete independent library root with an explicit identity."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import BASE, HERE, prepare_snapshot
from .run import audit, read, LIBRARY


class Direct(unittest.TestCase):
    def test_unchanged_public_catalog_and_all_shapes(self):
        report = read(HERE / "results.json.gz")
        self.assertEqual(audit(report), dict(cases=87, hardware_rows=37932, extra=[]))
        self.assertEqual(set(report["sources"]) - set(BASE), {"std/XIndexValid.xdl"})
        self.assertEqual({k for k in BASE if report["sources"][k] != BASE[k]},
                         {"std/coding.xdl", "std/XMux.xdl", "std/XOneHotDecode.xdl"})
        self.assertEqual(len({k.rsplit(".", 1)[0] for k in report["signatures"]}), 14)
        dual = read(LIBRARY / "dual/results.json.gz")
        for key, case in report["cases"].items():
            self.assertEqual(case.get("hardware"), dual["cases"][key].get("hardware"), key)

    def test_refuse_overwrite_and_changed_library(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "candidate"
            prepare_snapshot(HERE.parents[1] / "stdlib", root)
            marker = root / "std/XMux.xdl"
            marker.write_text("user edit")
            with self.assertRaises(FileExistsError):
                prepare_snapshot(HERE.parents[1] / "stdlib", root)
            self.assertEqual(marker.read_text(), "user edit")
            with self.assertRaisesRegex(ValueError, "wrong library input"):
                prepare_snapshot(root, root.parent / "second")
            self.assertFalse((root.parent / "second").exists())

    def test_missing_private_member_and_catalog_entry(self):
        for name, key in (("sources", "std/XIndexValid.xdl"), ("signatures", "std.coding.XMux")):
            report = read(HERE / "results.json.gz")
            report[name].pop(key)
            with self.assertRaises(ValueError):
                audit(report)

    def test_cost_omissions_and_regressions_are_visible(self):
        report = read(HERE / "results.json.gz")
        cost = report["cases"]["Select-3x2"]["hardware"]["sv"]["cost"]
        value = cost.pop("depth")
        with self.assertRaisesRegex(ValueError, "invalid cost"):
            audit(report)
        cost["depth"] = value + 100
        self.assertEqual(len(audit(report)["extra"]), 2)
