"""Reconstruct decision points and sampled values without XDL or Icarus."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.project import digest
from ..stage86projects import oracle
from ..stage86projects.frozen import LEAF, WORKSPACE
from ..stage86projects import HERE as CAPTURE
from . import HERE, fixture
from .snapshot import fingerprint


TOP, PACK = "Capture.xdl", "Pack.xdl"


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE / "results.json").read_bytes())

    def test_snapshots_and_rollback(self):
        r = self.data
        with TemporaryDirectory() as directory:
            root = Path(directory)
            fixture(root, workspace=WORKSPACE, manifest_name="xdl.toml", top_name=TOP, pack=PACK)
            files = {str(p.relative_to(root)): digest(p) for p in root.rglob("*.xdl")}
            self.assertEqual(files, r["initial"]["sources"])
            self.assertEqual(digest(root/"xdl.lock"), r["initial"]["lock"])
        for old, new, changed in (("initial", "renamed", {TOP, PACK}), ("renamed", "mismatch", set()),
                                  ("mismatch", "broken", {LEAF}), ("broken", "repaired", {LEAF})):
            a, b = r[old]["sources"], r[new]["sources"]
            self.assertEqual(a.keys(), b.keys())
            self.assertEqual({k for k in a if a[k] != b[k]}, changed)
        self.assertEqual(r["mismatch"]["versions"], r["renamed"]["versions"])
        self.assertEqual(r["initial"]["wave"], r["renamed"]["wave"])
        self.assertEqual(len({r[k]["netmap"] for k in ("initial", "renamed", "repaired")}), 3)
        for key in r["initial"].keys() - {"versions", "guards"}:
            self.assertEqual(r["initial"][key], r["restored"][key])
        for key in ("renamed", "repaired", "restored"):
            self.assertIn("E_STALE_MAP", r[key]["guards"]["previous"])
        self.assertIn("E_STALE_MAP", r["initial"]["guards"]["comment"])
        self.assertIn("E_STALE_RTL", r["initial"]["guards"]["rtl"])
        self.assertIn("E_IO", r["initial"]["guards"]["missing"])

    def test_fault_and_repair(self):
        r = self.data
        event = r["mismatch"]["diagnostic"]["event"]
        self.assertEqual((event["index"], event["phase"], event["signal"]), (2, "after", "ready_in"))
        self.assertEqual((event["expected"], event["actual"]), (1, 0))
        for key in ("mismatch", "broken"):
            self.assertEqual(r[key]["stimulus"], r["repaired"]["stimulus"])
        self.assertEqual(r["broken"]["diagnostic"]["instance"], "Capture.filter.compare")
        self.assertEqual(r["broken"]["lsp"]["code"], "E_NAME")
        self.assertEqual([x["code"] for x in r["editor"]], [
            "E_EDITOR_CHECK", "E_IO", -32602, -32602, -32801, "E_MODULE", "E_NAME", -32602, "E_MODULE"])
        for key, op in (("mismatch", ">="), ("repaired", ">")):
            loc = r[key]["location"]
            self.assertEqual(loc["source"], dict(file=LEAF, line=2, column=24, end_column=24+len(op)))
            self.assertEqual(loc["operator"], op)
            self.assertIn("Capture.pending.buf.full", loc["paths"]["before"])
            self.assertNotIn("Capture.pending.buf.full", loc["paths"]["after"])

    def test_every_wave_phase_against_reference(self):
        base = json.loads((CAPTURE / "results.json").read_bytes())
        self.assertEqual(self.data["compiler"], base["compiler"])
        for key, reference in (("renamed", "initial"), ("repaired", "strict")):
            snapshot = self.data[key]
            self.assertEqual(snapshot["trace"], base["history"][reference]["trace"])
            wave = snapshot["wave"]
            rows = list(oracle(strict=reference == "strict"))
            self.assertEqual(snapshot["inputs"], fingerprint([r["inputs"] for r in rows]))
            expected = []
            for row in rows:
                pins = row["inputs"]
                bound = (0, 32, 127, 255)[pins["profile"]]
                hit = pins["sample"] >= bound + int(reference == "strict")
                for side in ("before", "expect"):
                    if side not in row:
                        continue
                    sample = dict(**pins, **row[side], clk=int(side == "expect"))
                    sample["pending.buf.full"] = row[side]["valid_out"]
                    sample["filter.compare.limit"] = bound
                    sample["filter.compare.sample"] = pins["sample"]
                    sample["filter.compare.hit"] = int(hit)
                    expected.append({"Capture." + k: v for k, v in sample.items()})
            self.assertEqual((wave["samples"], wave["phases"]), (1034, 2067))
            self.assertEqual(wave["sha256"], fingerprint(expected))
            self.assertEqual(wave["reset_hit"], expected[0]["Capture.filter.compare.hit"])
            for phase, i in (("before", 1), ("after", 2)):
                self.assertEqual(len(wave["sample2"][phase]), 8)
                for name, value in wave["sample2"][phase].items():
                    self.assertEqual(expected[i][name], value)
