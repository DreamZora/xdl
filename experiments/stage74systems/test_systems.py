"""No host compiler or external tools are needed for workload contract checks."""
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from . import _archive, build, LENGTHS, PREFIX
from .__main__ import validate


class Workloads(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        # Generation must not depend on executing Xumi.
        cls.cases = build(Path(tmp.name), Path(sys.executable))

    def test_schema_and_files(self):
        self.assertEqual(self.cases.keys(), LENGTHS.keys())
        for name, project in self.cases.items():
            self.assertEqual(project["events"], name == "r8")
            self.assertEqual(len(project["rows"]), PREFIX)
            for file in (project["top"], *project["libs"], *project["images"].values()):
                self.assertTrue(Path(file).is_absolute() and Path(file).is_file())
            for row in project["rows"]:
                self.assertEqual(row.keys(), {"inputs", "expect"})
                self.assertEqual(row["expect"].keys(), project["rows"][0]["expect"].keys())

    def test_ram_uses_original_package(self):
        # 1.1.1 kept the same stimulus, so replaying the vectors alone cannot detect drift.
        self.assertEqual(_archive("stage60ram")["files"]["package.toml"],
                         "6bdd1a66ed7e24dfdb9262be18568b7e96259a61712e9b7347e0321330d45401")

    def test_prefix_exercises_real_work(self):
        r6c, n4b, r8, ram = [self.cases[k]["rows"] for k in ("r6c", "n4b", "r8", "ram")]
        self.assertEqual(next(n for n, row in enumerate(r6c, 1)
                              if row["expect"]["c_req"] and row["expect"]["d_req"]), 122)
        self.assertEqual(next(n for n, row in enumerate(n4b, 1)
                              if row["expect"]["beat_valid"] and row["expect"]["beat_ready"]), 342)
        self.assertEqual([i for i, row in enumerate(r8) if row["expect"]["wd_reset"]], [257, 258])
        self.assertEqual([i for i, row in enumerate(r8) if row["inputs"]["gpio_i"]], list(range(430, 462)))
        self.assertEqual((ram[841]["inputs"]["mask"], ram[842]["inputs"]["we"]), (1, 0))
        self.assertEqual(ram[842]["expect"], dict(q=23184, delayed=23184))

    def test_output_validation(self):
        rows = self.cases["ram"]["rows"][:1]
        first = dict(sample=1, before=None, after=rows[0]["expect"])
        summary = dict(engine="interpreter", status="ok", samples=1, checked=1)

        def stream(*data):
            return BytesIO(b"".join(json.dumps(x).encode() + b"\n" for x in data))

        validate(stream(first, summary), rows, False)
        for data in ((first,), (first, summary, summary), (first, dict(summary, checked=0)),
                     (dict(first, before={}), summary), (dict(first, sample=2), summary),
                     (dict(first, after={"q": 0}), summary)):
            with self.assertRaises(ValueError):
                validate(stream(*data), rows, False)
