"""Offline checks on measured replies with independently generated stimuli."""
import gzip
import json
from pathlib import Path
import unittest

from . import Design, FORMAL, sha, wire
from .report import audit, summarize


class Records(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = Path(__file__).parent / "rc2"
        cls.fixture = Design("r6c")

    def setUp(self):
        self.raw = (self.path/"samples.json.gz").read_bytes()
        self.data = json.loads(gzip.decompress(self.raw))
        self.system = self.data["systems"]["r6c"]
        self.rows = self.system["rows"]

    def test_summary(self):
        summary = json.loads((self.path/"summary.json").read_text())
        self.assertEqual(sha(self.raw), summary["sha256"])
        self.assertEqual(summarize(self.data), summary["results"])

    def test_repeat_window(self):
        root = self.path.parent / "repeat"
        raw = (root / "samples.json.gz").read_bytes()
        repeat = json.loads(gzip.decompress(raw))
        summary = json.loads((root / "summary.json").read_text())
        self.assertEqual(sha(raw), summary["sha256"])
        self.assertEqual(summarize(repeat), summary["results"])
        self.assertEqual((self.data["host"]["cpu"], repeat["host"]["cpu"]), (10, 12))
        for name, record in repeat["systems"].items():
            for field in ("manifest", "outputs", "replies"):
                self.assertEqual(record[field], self.data["systems"][name][field])

    def test_partial_or_wrong_program(self):
        for key, value in [("rounds", 2), ("compiler", "f"*64)]:
            with self.assertRaises(ValueError):
                summarize(dict(self.data, **{key: value}))

    def reject(self):
        with self.assertRaises(ValueError):
            audit(self.fixture, self.system, FORMAL)

    def test_missing_repair(self):
        self.rows.pop()
        self.reject()

    def test_process_reuse(self):
        fresh = [r for r in self.rows if r["mode"] == "fresh"]
        fresh[1]["pid"] = fresh[0]["pid"]
        self.reject()

    def test_stale_rtl(self):
        outputs = self.system["outputs"]
        outputs["image"]["sv"] = outputs["initial"]["sv"]
        self.reject()

    def test_hidden_error(self):
        self.system["outputs"]["error"]["primary"]["line"] += 1
        self.reject()

    def test_stale_trace_or_wrong_reuse(self):
        for step in ("leaf", "image", "port", "repair"):
            row = next(r for r in self.rows if r["mode"] == "hot" and r["step"] == step)
            reply = json.loads(self.system["replies"][row["response"]])
            if step == "repair":
                reply["plan_reused"] = False
            else:
                key = "commit_word" if step == "port" else "rd_data"
                reply["trace"][3]["after"][key] = 0x2000
            with self.assertRaises(ValueError):
                self.fixture.validate(wire(reply), step, "hot")
