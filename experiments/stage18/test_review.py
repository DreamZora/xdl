from hashlib import sha256
import json
import re
import unittest

from ..evidence import read_json
from .review import HERE, REPORTS, REVISION, validate


class Evidence(unittest.TestCase):
    def test_feedback_ids(self):
        docs = HERE.parents[1] / "docs"
        plan, results = [re.findall(r"^\| (F\d+) \|", (docs / name).read_text(), re.M)
                         for name in ("stage-12a.md", "feedback-results.md")]
        self.assertEqual(results, plan)
        self.assertEqual(plan, [f"F{i:02d}" for i in range(1, 25)])

    def test_full_irq_retry(self):
        summary = json.loads((HERE / "merged.json").read_bytes())
        self.assertEqual(set(summary["reports"]), set(REPORTS))
        raw = (HERE / "n4b.json").read_bytes()
        self.assertEqual(summary["reports"]["n4b/hardware"], sha256(raw).hexdigest())
        data = json.loads(raw)
        validate("n4b/hardware", data, summary["programs"])
        data["profiles"]["irq_retry"]["trace"]["samples"] -= 1
        with self.assertRaisesRegex(ValueError, "result differs"):
            validate("n4b/hardware", data, summary["programs"])

    def test_session_equivalence(self):
        programs = json.loads((HERE / "merged.json").read_bytes())["programs"]
        for mode, kind in (("interpreter", "default"), ("orc", "orc")):
            original = read_json(REVISION, f"experiments/session_trace/{mode}.json")
            merged = json.loads((HERE / f"check-{mode}.json").read_bytes())
            self.assertEqual(merged.pop("compiler"), programs[kind])
            original.pop("compiler")
            self.assertEqual(len(original.pop("pairs")), len(merged.pop("pairs")))
            self.assertEqual(merged, original)
