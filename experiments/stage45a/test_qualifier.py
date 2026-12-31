"""Offline checks for exact observations, margins, and archive coverage."""
import contextlib
import csv
from hashlib import sha256
import io
import json
import unittest

from ..stage39c.hardware import expected
from ..stage39c.project import encoded
from . import HERE, HOLDS, FORMATS, design, sources
from .front import cases
from .hardware import SEEDS, pinout
from .measure import summarize
from .oracle import trace


def sha(text):
    return sha256(text.encode()).hexdigest()


class Qualifier(unittest.TestCase):
    def test_edges(self):
        for h in HOLDS:
            rows, counts = trace(h)
            self.assertEqual(len(rows), 4*h+518)
            self.assertEqual(len(counts), 14)
            self.assertTrue(all(counts.values()))
            self.assertEqual(rows[h-1]["expect"]["pending_a"], h-1)
            self.assertEqual(rows[h]["expect"]["pending_a"], 0)
            self.assertEqual(rows[h]["expect"]["pending_b"], h)
            self.assertEqual(rows[h+1]["expect"]["pending_b"], 0)
            sample = rows[2*h+2]
            self.assertEqual(sample["before"]["pending_a"], h-1)
            self.assertEqual(sample["before"]["pending_b"], h)
            self.assertEqual(sample["expect"], dict(a=1, b=1, event_a=1, event_b=1,
                                                    pending_a=0, pending_b=0))
            self.assertEqual(rows[3*h+1]["expect"]["event_a"], 1)
            self.assertEqual(rows[3*h+2]["expect"]["event_b"], 1)

    def test_archive(self):
        report = json.loads((HERE/"results.json").read_bytes())
        self.assertEqual(report["seeds"], list(SEEDS))
        self.assertEqual(report["top"], sha((HERE/"DualFilter.xum").read_text()))
        self.assertEqual(set(report["cases"]), set(map(str, HOLDS)))
        for hold in HOLDS:
            case = report["cases"][str(hold)]
            d = design(hold)
            rows, counts = trace(hold)
            self.assertEqual(case["samples"], len(rows))
            self.assertEqual(case["vectors"], sha(encoded(rows)))
            self.assertEqual(case["coverage"], counts)
            self.assertEqual(case["first_after_a"], dict(early=hold, late=2*hold+3))
            observations = sha("\n".join(expected(d, rows))+"\n")
            for arm, source, size in zip(("ordinary", "typed"), sources(), (116, 102), strict=True):
                entry = case[arm]
                self.assertEqual(entry["source"], sha(source))
                self.assertEqual(entry["bytes"], len(source.encode()))
                self.assertEqual(entry["lines"], len(source.splitlines()))
                self.assertEqual(entry["state"], sum(d.outputs.values()))
                self.assertEqual(entry["nodes"], size)
                self.assertEqual(set(entry["hardware"]), set(FORMATS))
                for fmt, hw in entry["hardware"].items():
                    baseline = case["ordinary"]["hardware"][fmt]
                    self.assertEqual(hw["pins"], sha(pinout(d)))
                    self.assertEqual(hw["trace"], observations)
                    self.assertEqual(hw["cells"], baseline["cells"])
                    self.assertEqual(len(hw["route"]), len(SEEDS))
                    for (lc, mhz), (lc0, _) in zip(hw["route"], baseline["route"], strict=True):
                        self.assertEqual(lc, lc0)
                        self.assertGreaterEqual(mhz, 50)

    def test_probes(self):
        records = json.loads((HERE/"front.json").read_bytes())
        self.assertEqual(len(records), 28)
        for key, w, typ, _, _, bare, typed in cases():
            for mode, fault in (("bare", bare), ("marked", typed)):
                result = records[key][mode]
                if fault is None:
                    self.assertEqual(result, typ.replace("W", str(w)))
                else:
                    code, token, _ = fault
                    self.assertEqual((result["code"], result["token"]), (code, token))
                    self.assertEqual(result["end_column"]-result["column"], len(token))

    def test_timing_pairs(self):
        with (HERE/"samples.csv").open() as stream:
            samples = list(csv.DictReader(stream))
        with contextlib.redirect_stdout(io.StringIO()):
            summarize(samples)
        with self.assertRaises(ValueError):
            summarize(samples[:-1])
