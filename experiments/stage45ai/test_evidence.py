"""Verify every independent answer and reconstruct both interpreter and hardware observations."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage39c.hardware import expected
from . import HERE, PARAMS, TASKS, digest, material, prepare
from .grade import style, submission
from .hardware import FORMATS
from .hidden import design, vectors


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_bytes())

    def test_packets_and_first_drafts(self):
        answers = self.report["answers"]
        self.assertEqual(set(answers), set(TASKS))
        self.assertNotEqual(*self.report["compilers"].values())
        starts = []
        for task in TASKS:
            with TemporaryDirectory() as folder:
                packet = Path(folder)/"participant"
                prepare(task, packet)
                self.assertEqual({p.name: p.read_text() for p in packet.iterdir()}, material(task))
                self.assertTrue(style(task, packet))
            first = HERE/"answers"/task/"first"
            starts.append(int((first/"start").read_text()))
            self.assertTrue(style(task, first))
            self.assertEqual([p.name for p in first.parent.iterdir()], ["first"])
            result = answers[task]
            self.assertEqual(result["public"], dict(exit=0, diagnostic=""))
            self.assertTrue(result["style"] and result["passed"] and result["within_budget"])
            self.assertFalse(result["extra"])
            for key, value in submission(task, first).items():
                self.assertEqual(value, result[key])
            if task.endswith("typed"):
                self.assertEqual(result["baseline"]["exit"], 1)
                self.assertIn("E_SYNTAX", result["baseline"]["diagnostic"])
            else:
                self.assertEqual(result["public"], result["baseline"])
        self.assertEqual(starts, sorted(starts))

    def test_registered_faults(self):
        for task in TASKS:
            first = self.report["answers"][task]["faults"]
            self.assertIn("E_TYPE", first["width"]["error"])
            timing = first["timing"]["error"]
            self.assertIn("E_MISMATCH", timing)
            if task[0] == "a":
                self.assertIn("sample 8 phase=after signal=a expected=1 actual=0", timing)
                self.assertEqual(first["width"]["parameter"], 6)
            else:
                self.assertIn("sample 3 phase=after signal=billed expected=15 actual=9", timing)
                self.assertEqual(first["width"]["parameter"], 7)

    def test_hidden_observations(self):
        for kind in "ab":
            plain, typed = [self.report["answers"][kind+"-"+style]["cases"]
                            for style in ("plain", "typed")]
            for p in PARAMS:
                a, b = plain[str(p)], typed[str(p)]
                d = design(kind, p)
                rows, coverage = vectors(kind, p)
                stimulus = "".join(json.dumps(r, sort_keys=True)+"\n" for r in rows)
                pins = "\n".join(expected(d, rows))+"\n"
                responses = [dict(before=r.get("before"), after=r["expect"], sample=n+1)
                             for n, r in enumerate(rows)]
                responses.append(dict(status="ok", engine="interpreter",
                                      checked=len(rows), samples=len(rows)))
                simulation = "".join(json.dumps(r, sort_keys=True, separators=(",", ":"))+"\n"
                                     for r in responses)
                for run in (a, b):
                    self.assertTrue(run["passed"])
                    self.assertEqual(run["cycles"], len(rows))
                    self.assertEqual(run["coverage"], coverage)
                    self.assertEqual(run["vectors"], digest(stimulus))
                    self.assertEqual(run["trace"], digest(simulation))
                    self.assertEqual(set(run["hardware"]), set(FORMATS))
                    for record in run["hardware"].values():
                        self.assertEqual(record["trace"], digest(pins))
                        self.assertGreater(record["ff"], 0)
                        self.assertGreater(record["combinational"], 0)
                for fmt in FORMATS:
                    for key in ("ff", "combinational"):
                        self.assertEqual(a["hardware"][fmt][key], b["hardware"][fmt][key])
                self.assertEqual((a["nodes"], b["nodes"]), (116, 102) if kind == "a" else (56, 49))

    def test_known_boundaries(self):
        rows, _ = vectors("a", 255)
        self.assertEqual(rows[255]["expect"]["pending_a"], 255)
        self.assertEqual(rows[256]["expect"]["event_a"], 1)
        self.assertEqual(rows[256]["expect"]["pending_b"], 256)
        self.assertEqual(rows[257]["expect"]["event_b"], 1)
        rows, _ = vectors("b", 7)
        self.assertEqual(rows[2]["expect"]["billed"], rows[1]["inputs"]["amount"]+7)
        self.assertEqual(rows[37]["expect"], dict(done=0, tag=0, billed=0, priority_seen=0))
        self.assertEqual(rows[38]["expect"], rows[37]["expect"])
