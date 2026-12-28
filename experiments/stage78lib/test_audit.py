"""Inventory checks use Git and the archived data. The compiler is a separate replay."""

import json
from unittest import TestCase
from unittest.mock import patch

from . import CONTRACT, GENERATED, HERE, MIGRATIONS, RC, REV, ROOT
from . import digest, frozen, generated, inspect, metrics, scan


class Audit(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/"results.json").read_bytes())
        cls.files = frozen()

    def test_inputs(self):
        self.assertEqual((self.data["compiler"], self.data["commit"]), (RC, REV))
        self.assertEqual(self.data["inputs"], {k: digest(self.files[k]) for k in (CONTRACT, GENERATED, MIGRATIONS)})
        self.assertEqual(self.data["files"], sum(name.endswith(".xdl") for name in self.files))
        self.assertEqual(self.data["files"], 623)
        self.assertEqual(len(self.data["projects"]), 14)
        self.assertEqual(len(self.data["sites"]), 45)
        self.assertEqual(self.data["generated"], generated(self.files))
        self.assertEqual(len(self.data["generated"]), 5)
        self.assertTrue(all("fault" not in job and "Loop" not in job for job in self.data["generated"]))

    def test_generated_statement_and_false_matches(self):
        sample = {"demo.xdl": b"""import std.numeric as N
// inst skip = N.XExtend()
inst actual[i] = N.XExtend[W = 8](data_in = x)
inst user = N.Unrelated()
""", CONTRACT: self.files[CONTRACT]}
        hits = scan(sample, set())
        self.assertEqual(hits["XExtend"], [["demo.xdl", 3, "trial", "N"]])
        self.assertEqual(sum(map(len, hits.values())), 1)

    def test_project_identity(self):
        main = {"source": "demo.xdl", "instances": {"inst": {"source": {"line": 5}}}}
        kind = "std$numeric$$XExtend$W$8$E$1"
        graph = dict(paths={"Top": "Top", "Top.inst": kind}, sources={"fake.xdl": "0"*64},
                     definitions={"Top": main, kind: {"source": "fake.xdl"}})
        with patch("subprocess.check_output", return_value=json.dumps(graph).encode()), self.assertRaises(ValueError):
            inspect("unused", ROOT, ["demo.xdl"], {"demo.xdl": "demo.xdl"}, self.files)

    def test_counts(self):
        values = list(metrics(self.data))
        self.assertEqual(len(values), 44)
        self.assertEqual([sum(x) for x in list(zip(*values))[1:]], [52, 175, 16, 81, 2])
        entries = {key: nums for key, *nums in values}
        self.assertNotIn("std.flow.XStored", entries)
        self.assertEqual(entries["std.numeric.XExtend"], [18, 46, 3, 3, 0])
        self.assertEqual(entries["std.queues.XDelay"], [0, 0, 0, 7, 0])
        self.assertEqual(entries["std.bits.XMaskMerge"], [0, 0, 2, 0, 0])

    def test_published_table(self):
        expected = [(key, " / ".join(map(str, counts))) for key, *counts in metrics(self.data)]
        rows = []
        for line in (ROOT / "docs/stage-78lib.md").read_text().splitlines():
            if line.startswith("| `std."):
                name, counts, *_ = line.strip("| ").split(" | ")
                rows.append((name.strip("`"), counts))
        self.assertEqual(rows, expected)
