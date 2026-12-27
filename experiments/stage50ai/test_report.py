"""Check packet identity, paired observations and all first differences offline."""
import json
import unittest

from ..stage39c.hardware import expected as pins
from ..stage45ai.hardware import FORMATS
from ..stage48ai.test_report import stimulus, trace
from . import HERE, TASKS, WIDTHS
from .__main__ import key, libraries
from .grade import digest, submission
from .oracle import corrupt, design, expected, rows_for, vectors


class Report(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/"results.json").read_bytes())

    def test_first_drafts(self):
        self.assertEqual({k: v[:8] for k, v in self.data["compilers"].items()},
                         dict(baseline="ddbbd09c", candidate="38b858a2"))
        self.assertEqual(self.data["library"], libraries())
        self.assertEqual(set(self.data["answers"]), set(TASKS))
        self.assertEqual(set(self.data["templates"]), set(TASKS))
        starts = []
        for task in TASKS:
            path = HERE/"answers"/task/"first"
            starts.append(int((path/"start").read_text()))
            self.assertEqual([x.name for x in path.parent.iterdir()], ["first"])
            self.assertEqual(list(self.data["answers"][task]), ["first"])
            first = self.data["answers"][task]["first"]
            self.assertEqual(set(first["cases"]), set(map(key, WIDTHS)))
            for name, value in submission(task, path, 300).items():
                self.assertEqual(first[name], value)
            self.assertTrue(first["passed"] and first["method"] and first["within_budget"])
            self.assertFalse(first["extra"])
            self.assertEqual(first["public"], dict(exit=0, diagnostic=""))
            if task.endswith("library"):
                self.assertTrue(first["unchanged"])
                self.assertEqual(first["baseline"], first["public"])
            else:
                self.assertEqual(first["baseline"]["exit"], 1)
                self.assertIn("E_CALL", first["baseline"]["diagnostic"])
        self.assertEqual(starts, sorted(set(starts)))

    def check_fault(self, record, rows, samples):
        self.assertEqual(record["vectors"], stimulus(rows))
        for n, (row, actual) in enumerate(zip(rows, samples, strict=True), 1):
            for pin, val in row["expect"].items():
                if val != actual[pin]:
                    self.assertIn(f"E_MISMATCH: sample {n} phase=after signal={pin} "
                                  f"expected={val} actual={actual[pin]} ", record["error"])
                    return
        self.fail("expected mismatch")

    def test_mutations(self):
        seen = 0
        for task in TASKS:
            kind = task[0]
            for width in WIDTHS:
                rows, _ = vectors(kind, width)
                old = rows_for(kind, width, [r["inputs"] for r in rows], original=True)
                start = self.data["templates"][task][key(width)]
                self.assertEqual(start["original"], dict(trace=trace(old), vectors=stimulus(old)))
                self.check_fault(start["unmodified"], rows, (r["expect"] for r in old))
                faults = self.data["answers"][task]["first"]["cases"][key(width)]["faults"]
                changes = list(corrupt(kind, width, rows))
                self.assertEqual({name for name, _, _ in changes}, set(faults))
                for name, bad, n in changes:
                    self.assertEqual(faults[name]["sample"], n)
                    self.check_fault(faults[name], bad, expected(kind, width, [r["inputs"] for r in bad]))
                    seen += 1
        self.assertEqual(seen, 84)

    def test_observations(self):
        for task in TASKS:
            kind = task[0]
            for width in WIDTHS:
                w, s = width
                record = self.data["answers"][task]["first"]["cases"][key(width)]
                rows, hits = vectors(kind, width)
                self.assertTrue(record["passed"])
                self.assertEqual(record["coverage"], hits)
                self.assertEqual(record["cycles"], len(rows))
                self.assertEqual(record["vectors"], stimulus(rows))
                self.assertEqual(record["trace"], trace(rows))
                self.assertEqual(record["state"], w+s+1 if kind == "a" else 3*w+2*s+8)
                self.assertEqual(set(record["hardware"]), set(FORMATS))
                delivered = digest("\n".join(pins(design(kind, width), rows))+"\n")
                for fmt, hw in record["hardware"].items():
                    self.assertEqual(hw["trace"], delivered)
                    mul = (2 if kind == "a" else 1) if task.endswith("native") and fmt != "gates" else 0
                    self.assertEqual(hw["mul"], mul)

    def test_control_pairs(self):
        comparisons = json.loads((HERE/"control.json").read_bytes())
        self.assertEqual(set(comparisons), set(TASKS))
        first_count, controls = 0, 0
        for task in TASKS:
            samples = self.data["answers"][task]["first"]["cases"]
            self.assertEqual(set(samples), set(comparisons[task]))
            for label, result in samples.items():
                evidence = comparisons[task][label]
                self.assertEqual(set(evidence), set(FORMATS))
                for fmt, first in result["hardware"].items():
                    pair = evidence[fmt]
                    first_count += 1
                    self.assertEqual("control" in pair, task.startswith("b-"))
                    for variant, stats in pair.items():
                        hw = first if variant == "first" else stats
                        self.assertEqual(hw["ff"], first["ff"])
                        self.assertEqual(hw["trace"], first["trace"])
                        self.assertEqual(hw["mul"], first["mul"])
                        cells = stats["cells"]
                        self.assertGreater(stats["depth"], 0)
                        self.assertEqual(sum(cells.values()), hw["combinational"]+hw["ff"])
                        self.assertEqual(sum(v for k, v in cells.items() if "DFF" in k), hw["ff"])
                        if variant == "control":
                            controls += 1
                            self.assertNotEqual(first["source"], hw["source"])
        self.assertEqual((first_count, controls), (96, 48))
