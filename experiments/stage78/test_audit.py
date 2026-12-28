"""Check the development run against preserved observations and the feedback index."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
from unittest import TestCase

from .__main__ import ROOT, SUITES, verify


class Audit(TestCase):
    def test_joint_run(self):
        summary = json.loads(Path(__file__).with_name("summary.json").read_bytes())
        base = json.loads((ROOT / "experiments/stage77/rc1/unified.json").read_bytes())
        self.assertEqual(summary["baseline"], base["package"]["compiler"])
        self.assertNotEqual(summary["compiler"], summary["baseline"])
        self.assertEqual(set(summary["reports"]), set(SUITES))
        for name, path in SUITES.items():
            reference = ROOT / "experiments" / ("stage78"+name) / path
            data = json.loads(reference.read_bytes())
            identity = data["identity"] if name == "lang" else data
            identity["compiler"] = summary["compiler"]
            actual = (json.dumps(data, indent=2, sort_keys=True)+"\n").encode()
            result = summary["reports"][name]
            self.assertEqual(sha256(actual).hexdigest(), result["actual"])
            self.assertEqual(verify(name, data, summary["compiler"]), result["reference"])
            with self.assertRaises(ValueError):
                verify(name, data, summary["baseline"])

    def test_next_decisions(self):
        docs = ROOT / "docs"
        history = (docs/"feedback-rc1.md").read_text()
        old = re.findall(r"^\| (F\d+) \|", history, re.M)
        self.assertCountEqual(old, [f"F{i:02d}" for i in range(1, 47)])
        original = (docs/"language-feedback.md").read_text()
        new = ["F47", "F48", "F49", "F50"]
        for key in new:
            self.assertEqual(len(re.findall(r"^## " + key + r" ", original, re.M)), 1)
        rows = (docs/"feedback-78.md").read_text().splitlines()
        assigned = Counter()
        for line in rows:
            if line.startswith("| F"):
                _, items, owner, evidence, _ = line.split("|")
                self.assertIn(int(owner), range(79, 91))
                self.assertIn("](", evidence)
                assigned.update(items.split())
        self.assertEqual(assigned, Counter(old + new))
