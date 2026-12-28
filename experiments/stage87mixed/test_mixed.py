"""Exercise the independent queue model, control errors and paired acceptance."""
from collections import Counter
from copy import deepcopy
from itertools import permutations
import json
import unittest

from ..stage83legacy import read
from ..stage87decode import HERE as PREVIOUS
from . import CASES, HERE, LIMITS, OLD, Pairing, rows
from .__main__ import CPUS, LABELS, schedule
from .checks import invalid, wrong
from .report import audit, decide, guard, verify_controls, verify_samples


class PairingModel(unittest.TestCase):
    def test_before_uses_current_backpressure_and_old_heads(self):
        seq = list(rows(129, 14))
        self.assertNotIn("before", seq[0])
        self.assertEqual(seq[0]["expect"]["offer"], 0)
        self.assertEqual(seq[7]["expect"]["space"], 0)
        self.assertEqual(seq[8]["before"]["space"], 1)
        self.assertEqual(seq[8]["before"]["payload"], 10**19)
        self.assertEqual(seq[8]["expect"]["payload"], 2**64-1)
        self.assertEqual(seq[8]["inputs"]["word"], 2**64)
        self.assertEqual(seq[8]["expect"]["time_out"], seq[5]["inputs"]["stamp"])
        deliveries = [r["before"]["payload"] for r in seq[1:]
                      if r["before"]["offer"] and r["inputs"]["take"]]
        self.assertEqual(deliveries, [*LIMITS, 2**129-1, 0])

    def test_reset_under_load(self):
        seq = list(rows(129, 4096))
        resets = [r for r in seq[1:] if r["inputs"]["rst"]]
        self.assertTrue(any(r["before"]["offer"] and r["inputs"]["take"] for r in resets))
        for row in resets:
            self.assertEqual(row["expect"], seq[0]["expect"])

    def test_first_phase_port_and_subsequent_parse_error(self):
        case = Pairing()
        for index, phase in ((1024, "before"), (1025, "after")):
            bad, response = wrong(case, index)
            self.assertTrue(bad.endswith(b"{broken\n"))
            msg = json.loads(response)
            self.assertEqual(len(msg["trace"]), index-1)
            event = msg["diagnostic"]["event"]
            self.assertEqual(event["signal"], "payload")
            self.assertEqual(event["phase"], phase)
            self.assertEqual(event["actual"] ^ event["expected"], 2**128)
            broken = json.loads(bad.splitlines()[index-1])
            original = json.loads(case.lines[index-1])
            self.assertNotEqual(broken["expect"]["id"], original["expect"]["id"])
        faults = dict(invalid(case))
        self.assertEqual(len(faults), 15)
        self.assertEqual(sum(b"duplicate port" in reply for _, reply in faults.values()), 4)
        self.assertEqual(json.loads(faults["1025-negative"][1])["diagnostic"]["event"],
                         {"index": 1025, "kind": "sample"})

    def test_all_orders_and_threshold(self):
        sessions = list(schedule())
        for name in CASES:
            for cpu in CPUS:
                labels = [label for core, _, case, label in sessions if case == name and core == cpu]
                self.assertEqual(Counter(zip(*[iter(labels)]*3)), dict.fromkeys(permutations(LABELS), 17))
        self.assertFalse(guard(dict(base=90, repeat=100, fast=105))["risk"])
        self.assertTrue(guard(dict(base=100, repeat=90, fast=106))["risk"])


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = read(HERE / "samples.json.gz")
        cls.report = audit(cls.data)

    def test_shared_windows(self):
        self.assertEqual(self.report["processes"], 3060)
        self.assertEqual(self.report["timed_requests"], 21420)
        self.assertEqual(self.report["matched_observations"], 88381368)
        decision = self.report["decision"]
        self.assertFalse(decision["trial_pass"])
        self.assertEqual(Counter(m for *_, m in decision["long_not_confirmed"]),
                         {"wall": 10, "cpu": 1})
        self.assertEqual(Counter(m for *_, m in decision["risks"]), {"tail": 14})
        self.assertIn(["12", "mixed", "source", "tail"], decision["risks"])

    def test_same_four_sources_replays_and_replies_as_87b(self):
        previous = read(PREVIOUS / "samples.json.gz")
        for name in OLD:
            self.assertEqual(self.data["inputs"][name]["info"], previous["inputs"][name])
            for key, n in (("reuse", "2"), ("long", "16384")):
                expected = previous["inputs"][name]["files"][n]["traces"]["interpreter"]
                self.assertEqual(self.data["timed"][name][key][1], expected)

    def test_no_average_can_cancel_a_single_failure(self):
        windows = deepcopy(self.report["windows"])
        for cases in windows.values():
            for stages in cases.values():
                for phase in stages.values():
                    for metric in ("wall", "cpu"):
                        if metric in phase:
                            phase[metric]["faster"] = True
                    for metric in ("tail", "peak"):
                        phase[metric]["risk"] = False
        self.assertTrue(decide(windows)["trial_pass"])
        for key, metric in (("cold", "tail"), ("again", "peak"), ("repair", "tail"),
                            ("again", "cpu"), ("long", "wall")):
            modified = deepcopy(windows)
            record = modified["12"]["mixed"][key][metric]
            for flag in ("risk", "faster"):
                if flag in record:
                    record[flag] = not record[flag]
            self.assertFalse(decide(modified)["trial_pass"])

    def test_control_tampering(self):
        for key in ("identity", "prefix", "orc", "recovery", "trace"):
            data = {k: deepcopy(v) for k, v in self.data.items() if k != "samples"}
            if key == "identity":
                data["tools"]["fast"] = data["tools"]["base"]
            if key == "prefix":
                data["inputs"]["pipe"]["files"]["bad"] = "changed"
            if key == "orc":
                data["controls"]["mixed"]["llvm"].pop("reject")
            if key == "recovery":
                data["controls"]["narrow"]["llvm"].pop("repair-1025-negative")
            if key == "trace":
                data["timed"]["alu"]["error"][1] = ""
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify_controls(data)

    def test_invalid_or_missing_sample(self):
        for fault in ("order", "short", "peak", "wall", "cpu", "reply"):
            rows = list(self.data["samples"])
            row = rows[0] = deepcopy(rows[0])
            timing = row["timings"]
            if fault == "order":
                rows.pop(0)
            if fault == "short":
                timing.pop("repair")
            if fault == "peak":
                timing["reuse"]["peak_kib"] = 1
            if fault == "wall":
                timing["long"]["wall"] += 1
            if fault == "cpu":
                timing["again"]["cpu"] = 0
            if fault == "reply":
                timing["error"]["response"] = "changed"
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                verify_samples(dict(self.data, samples=rows))
