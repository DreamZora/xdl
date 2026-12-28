"""Reconstruct sealed packet scores, pin hashes and faults without a compiler."""
import json
import re
from unittest import TestCase

from ..stage33b.__main__ import digest as file_hash
from ..stage39c.hardware import expected as pin_trace
from ..stage48ai.grade import digest
from . import HERE, TASKS, WIDTHS
from .cost import verify
from .grade import submission
from .oracle import corrupt, design, expected, vectors


def stimulus(rows):
    return digest("".join(json.dumps(row, sort_keys=True)+"\n" for row in rows))


def simulation(rows):
    lines = [dict(before=v.get("before"), after=v["expect"], sample=i) for i, v in enumerate(rows, 1)]
    lines.append(dict(samples=len(rows), checked=len(rows), status="ok", engine="interpreter"))
    return digest("".join(json.dumps(v, sort_keys=True, separators=(",", ":"))+"\n" for v in lines))


class Archive(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = json.loads((HERE/"results.json").read_bytes())

    def test_only_original_submissions(self):
        self.assertEqual(set(self.archive["answers"]), set(TASKS))
        self.assertEqual(set(self.archive["templates"]), set(TASKS))
        self.assertEqual({k: v[:8] for k, v in self.archive["compilers"].items()},
                         dict(baseline="363ed866", candidate="59d1a94a"))
        starts = []
        for task in TASKS:
            records = self.archive["answers"][task]
            self.assertEqual(set(records), {"first"})
            answer = records["first"]
            folder = HERE/"answers"/task/"first"
            self.assertFalse((folder.parent/"repair").exists())
            starts.append(int((folder/"start").read_text()))
            for field, value in submission(task, folder, 300).items():
                self.assertEqual(answer[field], value)
            self.assertEqual(answer["extra"], [])
            self.assertTrue(answer["within_budget"] and answer["passed"] and answer["method"])
            self.assertEqual(answer["public"], dict(exit=0, diagnostic=""))
            self.assertEqual(answer["baseline"]["exit"], int(task.endswith("native")))
            self.assertEqual(answer["unchanged"], task.endswith("plain"))
            self.assertEqual(set(answer["cases"]), set(map(str, WIDTHS)))
        self.assertEqual(starts, sorted(starts))

    def assert_difference(self, result, samples, actual):
        self.assertEqual(result["vectors"], stimulus(samples))
        i, p = next((i, p) for i, row in enumerate(samples) for p in ("before", "expect")
                    if row.get(p) != actual[i].get(p))
        phase = "before" if p == "before" else "after"
        match = re.search(rf"E_MISMATCH: sample {i+1} phase={phase} signal=(\w+) expected=(\d+) "
                          r"actual=(\d+) inputs=(\{.*?\}) in ", result["error"])
        self.assertIsNotNone(match, result)
        self.assertEqual(int(match[2]), samples[i][p][match[1]])
        self.assertEqual(int(match[3]), actual[i][p][match[1]])
        self.assertNotEqual(match[2], match[3])
        self.assertEqual(json.loads(match[4]), samples[i]["inputs"])

    def test_templates_scores_and_hardware(self):
        for task in TASKS:
            kind = task[0]
            for w in WIDTHS:
                with self.subTest(task=task, width=w):
                    samples, counts = vectors(kind, w)
                    template = self.archive["templates"][task][str(w)]
                    old = expected(kind, w, [row["inputs"] for row in samples], old=True)
                    self.assertEqual(template["original"], dict(vectors=stimulus(old), trace=simulation(old)))
                    self.assert_difference(template["unmodified"], samples, old)
                    result = self.archive["answers"][task]["first"]["cases"][str(w)]
                    self.assertTrue(result["passed"])
                    self.assertEqual(result["coverage"], counts)
                    self.assertEqual(result["cycles"], len(samples))
                    self.assertEqual(result["state"], 4*w+1 if kind == "a" else w+3)
                    self.assertEqual(result["vectors"], stimulus(samples))
                    self.assertEqual(result["trace"], simulation(samples))
                    self.assertEqual(len(result["faults"]), 3)
                    for label, bad, location in corrupt(kind, w, samples):
                        failed = result["faults"][label]
                        self.assertEqual((failed["sample"], failed["phase"]), location)
                        self.assert_difference(failed, bad, expected(kind, w, [v["inputs"] for v in bad]))
                    self.assertEqual(set(result["hardware"]), {"sv", "v", "rtlil", "gates"})
                    trace = digest("\n".join(pin_trace(design(kind, w), samples))+"\n")
                    for h in result["hardware"].values():
                        self.assertEqual(h["trace"], trace)
                        self.assertEqual(h["ff"], result["state"])
                        self.assertGreater(h["combinational"], 0)

    def test_cost_controls(self):
        verify(self.archive, json.loads((HERE/"cost.json").read_bytes()))
        for kind in "ab":
            plain, native = [self.archive["answers"][kind+"-"+arm]["first"]["cases"]
                             for arm in ("plain", "native")]
            for w in map(str, WIDTHS):
                for fmt in plain[w]["hardware"]:
                    delta = native[w]["hardware"][fmt]["combinational"] - plain[w]["hardware"][fmt]["combinational"]
                    if kind == "a":
                        self.assertEqual(delta, 0)
                    else:
                        self.assertEqual(delta, max(0, int(w)-2) + 5*int(fmt in ("sv", "v")))

    def test_timing_linkage(self):
        data = json.loads((HERE/"samples.json").read_bytes())
        self.assertEqual(data["report"], file_hash(HERE/"results.json"))
        self.assertEqual(data["pairs"], 32)
        points = data["nanoseconds"]
        self.assertEqual(set(points), {"a-1", "a-31", "b-1", "b-31"})
        for group, arms in points.items():
            self.assertEqual(set(arms), {task for task in TASKS if task.startswith(group[0])})
            for values in arms.values():
                self.assertEqual(len(values), data["pairs"])
                self.assertTrue(all(type(n) is int and n > 0 for n in values))
