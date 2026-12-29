from unittest import TestCase

from . import HERE, digest, read, review
from ..legacy_patch import REVISION, release_tree


class Migration(TestCase):
    def setUp(self):
        self.data = read(HERE / "results.json")

    def test_complete(self):
        self.assertEqual(review(self.data)["samples_per_install"], 178)

    def test_historical_library_sources(self):
        self.assertEqual(REVISION, self.data["kits"]["1.0.1"]["commit"])
        with release_tree(catalog=True) as tree:
            self.assertTrue((tree / "xdl_tools/catalog/std.toml").is_file())
            for key, stamp in self.data["catalogs"]["standard"]["checked"].items():
                module = key.rsplit(".", 1)[1]
                self.assertEqual(digest((tree / f"stdlib/std/{module}.xdl").read_bytes()), stamp)
        self.assertFalse(tree.exists())

    def test_wrong_selection(self):
        self.data["catalogs"]["standard"] = self.data["catalogs"]["experiment"]
        with self.assertRaisesRegex(ValueError, "catalog"):
            review(self.data)

    def test_rollback_missing_pin(self):
        del self.data["rollback"]["XStored"][0]["signature"]["outputs"]["ready_in"]
        with self.assertRaisesRegex(ValueError, "pins"):
            review(self.data)

    def test_same_bad_trace_in_all_versions(self):
        for phase in ("old", "new", "rollback"):
            self.data[phase]["XNarrow"][0]["reply"] = self.data[phase]["XNarrow"][1]["reply"]
        with self.assertRaisesRegex(ValueError, "simulation"):
            review(self.data)

    def test_incomplete_trial_or_locks(self):
        for key, path in (("trials", "rows"), ("locks", "downgrade")):
            data = read(HERE / "results.json")
            data[key][path].popitem()
            with self.assertRaisesRegex(ValueError, "calls or locks"):
                review(data)
