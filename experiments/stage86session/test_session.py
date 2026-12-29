"""Keep the independently tested programs distinct from the combined binary."""
import gzip
import json
import unittest

from ..stage86bounded import HERE as GRAPH
from ..stage86reuse.__main__ import verify as paired
from ..stage87cold.report import SECOND
from . import HERE, PATCH
from .check import verify


def load(folder, name):
    return json.loads(gzip.decompress((folder / name).read_bytes()))


class Session(unittest.TestCase):
    def test_construction_and_peak(self):
        results = verify(load(HERE, "checks.json.gz"))
        self.assertEqual(sum(map(len, results.values())), 15)

    def test_cannot_substitute_isolated_build(self):
        data = load(HERE, "checks.json.gz")
        data["regular"] = load(GRAPH, "checks.json.gz")
        with self.assertRaisesRegex(ValueError, "changed lock"):
            verify(data)

    def test_missing_ancestor_rejected(self):
        data = load(HERE, "checks.json.gz")
        markers = data["eviction"]["32"]["rows"]["right_swap"]["markers"]
        markers.remove("+Bridge$P$1")
        with self.assertRaisesRegex(ValueError, "admission"):
            verify(data)

    def test_both_windows_use_combined_binary(self):
        combined = json.loads((HERE / "build.json").read_bytes())
        separate = json.loads((GRAPH / "build.json").read_bytes())
        cold = json.loads((SECOND / "builds.json").read_bytes())["builds"]["fast"]
        self.assertEqual(len({combined["compiler"], separate["compiler"], cold["compiler"]}), 3)
        result = paired(HERE / "results", patch=PATCH)
        self.assertEqual(len(result["windows"]), 2)
        self.assertTrue(0 <= result["windows"][0]["host"]["load_start"][0] < 12)
        for window in result["windows"]:
            self.assertEqual(set(window["systems"]), {"r6c", "n4b"})
            for report in window["systems"].values():
                self.assertEqual(len(report["steps"]), 11)

    def test_extra_work_on_failed_edits(self):
        from .miss import verify as misses
        data = load(HERE, "miss.json.gz")
        self.assertEqual(len(list(misses(data))), 4)
        rows = data["windows"]["10"]["n4b"]
        next(r for r in rows if r[0] == "error")[5] = 0
        with self.assertRaisesRegex(ValueError, "unexpected error work"):
            list(misses(data))
