"""Rebuild offline expectations and verify both reports without EDA binaries."""
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from ...baselines.runner import FORMATS
from ...example_history import ROOT as ARCHIVE
from ...stage6a.oracle import vectors_text
from ...syntax.verify_rtl import ROOT
from .. import baseline
from . import SOURCES
from .check import prepare
from .faults import FAULTS

HERE = Path(__file__).resolve().parent


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = json.loads((HERE / "results.json").read_text())
        cls.rows, cls.scenarios = prepare()

    def test_sources_and_vectors(self):
        r = self.result
        self.assertEqual(set(r["engines"]), {"interpreter", "orc"})
        self.assertEqual(r["scenarios"], self.scenarios)
        old = json.loads((HERE.parent / "baseline/results.json").read_text())["projects"]["dependencies"]
        self.assertEqual(r["legacy"]["mapping"]["sources"], old["sources"])
        self.assertEqual(r["legacy"]["vectors_sha256"], old["vectors_sha256"])
        self.assertEqual(r["legacy"]["effects"], old["observations"]["effects"])
        for key, rows in (("pipe", self.rows), ("legacy", baseline.old_rows())):
            record = r[key]
            text = vectors_text(SimpleNamespace(vectors=rows))
            self.assertEqual(record["vectors_sha256"], sha256(text.encode()).hexdigest())
            self.assertEqual(record["samples"], len(rows))
            top = "PipeCore32" if key == "pipe" else "IrqCore32"
            paths = [ARCHIVE / f"examples/rv32/{top}.xdl", *((ARCHIVE / p).with_suffix(".xdl") for p in SOURCES[1:])]
            sources = {p.name: sha256(p.read_bytes()).hexdigest() for p in paths}
            self.assertEqual(record["mapping"]["sources"], sources)
            self.assertEqual(record["mapping"]["children"], 6)
            self.assertEqual(set(record["hardware"]), set(FORMATS))
            for design in record["hardware"].values():
                self.assertEqual(design["cells"], sum(design["kinds"].values()))
                self.assertEqual(design["cells"], design["metadata"]+design["flops"]+design["combinational"])
                self.assertGreater(design["depth"], 0)
                self.assertGreater(design["flops"], 0)

    def test_first_differences(self):
        records = self.result["faults"]
        self.assertEqual(set(records), set(FAULTS))
        text = (ARCHIVE / SOURCES[0]).with_suffix(".xdl").read_text()
        current = (ROOT / SOURCES[0]).read_text()
        for name, (file, old, _, expected) in FAULTS.items():
            record = records[name]
            self.assertEqual(record["source"], Path(file).with_suffix(".xdl").name)
            self.assertEqual(current.count(old), 1, name)
            if name == "take_old_error":
                old = "discard ? OFFER : rsp_error ? ENTER"  # Before the Phase enum.
            self.assertEqual(text.count(old), 1)
            self.assertEqual(record["line"], text[:text.index(old)].count("\n")+1)
            self.assertEqual(tuple(record["first_difference"]), expected)
            self.assertEqual(set(record["hardware"]), set(FORMATS))
            sample, edge, pin, want, got = expected
            self.assertEqual(self.rows[sample-1][2 if edge == "before" else 1][pin], want)
            self.assertNotEqual(want, got)
            self.assertIn(f"drive {pin} =", text.splitlines()[record["diagnostic"][0]-1])
            for fmt, design in record["hardware"].items():
                self.assertNotEqual(design["sha256"], self.result["pipe"]["hardware"][fmt]["sha256"])
