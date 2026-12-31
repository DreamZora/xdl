"""Check the archived frames and deliberately corrupt individual cache decisions."""
from copy import deepcopy
import gzip
import unittest

from xumi_tools.coverage import decode
from .edges import OUTPUT, sequences, validate


class SnapshotChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = decode(gzip.decompress(OUTPUT.read_bytes()))
        cls.steps = {step.name: (step, row) for step, row in zip(
            sequences()["cross"], cls.data["suites"]["cross"], strict=True)}

    def reply(self, name, mode="hot"):
        return decode(self.data["replies"][self.steps[name][1][mode]].encode())

    def test_archive(self):
        validate(self.data)
        self.assertEqual({k: len(v) for k, v in self.data["suites"].items()},
                         dict(edges=43, late=23, cross=26, direct=4))

    def test_identical_files_different_binding(self):
        first = self.steps["repeat_steps"][0]
        second = self.steps["swapped"][0]
        self.assertEqual(first.files, second.files)
        self.assertEqual(first.request | {"libraries": second.request["libraries"]}, second.request)
        self.assertNotEqual(first.request, second.request)
        for name in ("swapped", "renamed", "changed_gate", "other_root"):
            step, _ = self.steps[name]
            hot, cold = self.reply(name), self.reply(name, "cold")
            for field in ("artifacts", "trace"):
                if name == "renamed" and field == "trace":
                    self.assertEqual(hot[field], self.reply("repeat_steps")[field])
                    continue
                stale = {field: self.reply("repeat_steps")[field]}
                with self.subTest(name=name, stale=field), self.assertRaises(ValueError):
                    step.check(hot | stale, cold | stale)

    def test_reuse_order_and_plans(self):
        for name in ("first_steps", "first_events", "repeat_events", "repaired_steps", "restored"):
            hot = self.reply(name)
            for stale in ({"plan_reused": not hot["plan_reused"]},
                          {"reused": list(reversed(hot["reused"]))}):
                with self.subTest(name=name, stale=stale), self.assertRaises(ValueError):
                    self.steps[name][0].check(hot | stale, self.reply(name, "cold"))

    def test_fault_or_prefix_missing(self):
        for name in ("budget", "duplicate", "vector", "private", "new_source", "new_parameter"):
            wrong = self.reply(name)
            if name == "vector":
                wrong["trace"].clear()
            else:
                wrong["diagnostic"]["primary"]["line"] += 1
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.steps[name][0].check(wrong, wrong)

    def test_compiler_lock_or_sequence_changed(self):
        for field in ("programs", "locks", "suites"):
            data = deepcopy(self.data)
            if field == "programs":
                data[field]["candidate"] = data[field]["rc2"]
            elif field == "locks":
                data[field]["image"]["restored"] = data[field]["image"]["lock"]
            else:
                data[field]["direct"].pop()
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate(data)
