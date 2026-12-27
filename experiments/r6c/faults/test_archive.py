"""Recreate every mutation hash and the separate changed input trace offline."""
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from ...baselines.runner import FORMATS
from ...stage5.runner import edit
from ...stage6a.oracle import vectors_text
from ...syntax.verify_rtl import ROOT
from .. import single
from . import COPY, PLAN, DROPPED_RESET, FAULTS, calendar, where


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = json.loads(Path(__file__).with_name("results.json").read_text())
        cls.reference = json.loads(Path(single.__file__).with_name("results.json").read_text())
        cls.rows, cls.ranges = calendar()
        cls.text = {Path(p).name: (ROOT / p).read_text() for p in single.SOURCES}

    def test_baseline(self):
        r = self.result
        self.assertEqual(set(r["engines"]), {"interpreter", "orc"})
        self.assertEqual(r["ranges"], self.ranges)
        self.assertEqual(r["sources"], self.reference["sources"])
        self.assertEqual(r["sources"], {k: sha256(v.encode()).hexdigest() for k, v in self.text.items()})
        self.assertEqual(r["clean"]["vectors_sha256"], self.reference["vectors_sha256"])
        self.assertEqual(r["clean"]["mapping"], self.reference["mapping"])
        site = self.text[COPY].splitlines()[r["clean"]["plan_call"]["line"]-1]
        self.assertIn("inst plan = DmaPlan(", site)
        for target in FORMATS:
            self.assertEqual(r["clean"]["hardware"][target]["sha256"],
                             self.reference["hardware"][target]["sha256"])

    def test_mutations(self):
        self.assertEqual(set(self.result["mutations"]), set(FAULTS))
        for name, (file, old, new, fault) in FAULTS.items():
            with self.subTest(name=name):
                record = self.result["mutations"][name]
                self.assertEqual(record["source"], file)
                self.assertEqual(record["instance"], "DmaCopy.plan" if file == PLAN else "DmaCopy")
                self.assertEqual(record["line"], self.text[file][:self.text[file].index(old)].count("\n")+1)
                text = edit(self.text[file], old, new)
                self.assertEqual(record["mutated_sha256"], sha256(text.encode()).hexdigest())
                self.assertEqual(tuple(record["first_difference"]), fault)
                self.assertIn(f"drive {fault[2]} =", self.text[COPY].splitlines()[record["diagnostic"][0]-1])
                for key, value in where(self.ranges, fault[0]).items():
                    self.assertEqual(record[key], value)
                self.assertEqual(set(record["hardware"]), set(FORMATS))
                for target, data in record["hardware"].items():
                    self.assertNotEqual(data["sha256"], self.result["clean"]["hardware"][target]["sha256"])

    def test_only_input_changed(self):
        n = DROPPED_RESET[0]
        prefix = self.rows[:n]
        pins, after, before = prefix[-1]
        prefix[-1] = pins | dict(rst=0), after, before
        record = self.result["missed_reset"]
        self.assertEqual(record["hardware"], self.result["clean"]["hardware"])
        self.assertEqual(tuple(record["first_difference"]), DROPPED_RESET)
        text = vectors_text(SimpleNamespace(vectors=prefix))
        self.assertEqual(sha256(text.encode()).hexdigest(), record["vectors_sha256"])
