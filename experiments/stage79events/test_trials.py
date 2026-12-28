from collections import Counter
import json
import unittest

from . import HERE, archived, edits, events, read
from .report import paired, replay, report


class Checks(unittest.TestCase):
    def test_thresholds(self):
        faster = [dict(A=100, B=85, R=102)]*12
        self.assertEqual(paired(faster, True)["direction"], "faster")
        self.assertEqual(paired(faster, False)["direction"], "uncertain")
        slower = [dict(A=100, B=145, R=102)]*12
        self.assertEqual(paired(slower, True)["direction"], "slower")
        noisy = [dict(A=100, B=145, R=120)]*12
        self.assertEqual(paired(noisy, True)["direction"], "uncertain")
        with self.assertRaises(ValueError):
            paired(faster[:-1], True)

    def test_history(self):
        rows = list(edits.schedule())
        self.assertEqual(len(rows), 6366)
        for label in "ABR":
            seq = [step for i, step, mode, key in rows if i and mode == "hot" and key == label]
            self.assertEqual(seq, list(edits.STEPS)*101)
        for step in edits.STEPS:
            first = [k for i, s, mode, k in rows if mode == "hot" and s == step]
            counts = Counter("".join(first[i:i+3]) for i in range(0, len(first), 3))
            self.assertEqual(len(counts), 6)
            self.assertEqual(set(counts.values()), {16, 17})

    def test_phase_overlap(self):
        phases = {k: 1 for k in events.KEYS | events.EXTRA}
        phases.update(build_ns=5, kernel_ns=10, kernel_cpu_ns=9)
        events.validate_phases(phases, True)
        phases["copy_cpu_ns"] = 9
        with self.assertRaises(ValueError):
            events.validate_phases(phases, True)


class Archive(unittest.TestCase):
    def test_audit(self):
        result = report(HERE)
        self.assertEqual(result, json.loads((HERE/"summary.json").read_bytes()))
        for row in result["windows"]:
            self.assertEqual(len(row["comparisons"]), 23)
            if row["excluded"]:
                self.assertEqual({v["direction"] for v in row["comparisons"].values()}, {"uncertain"})

    def test_incomplete(self):
        data = read(HERE/"1.json.gz")
        data["events"][0]["values"]["B"]["session"]["reply"] += 1
        with self.assertRaises(ValueError):
            replay(data, archived())
        data["edits"]["rows"].pop()
        with self.assertRaises(ValueError):
            edits.verify(data["edits"], data["cpu"])
