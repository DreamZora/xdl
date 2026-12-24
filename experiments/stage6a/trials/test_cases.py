"""Check trial coverage without running or generating model answers."""

from collections import Counter
import unittest

from .cases import TASKS, WIDTHS, contract, prompt, starter, vectors


class TrialCases(unittest.TestCase):
    def test_inventory_and_interface(self):
        self.assertEqual(Counter(t.split("_")[0] for t in TASKS),
                         dict(generate=2, diagnostic=2, behavior=2))
        self.assertEqual(WIDTHS, (1, 4, 8, 65))
        for task, count in zip(TASKS, (5562, 568, 844, 568, 422, 568)):
            seen = 0
            for w in WIDTHS:
                name, inputs, outputs = contract(task, w)
                self.assertIn(f"module {name}[W: pos = 8]", prompt(task))
                clocked = bool(inputs.pop("clk", None))
                rows = list(vectors(task, w))
                self.assertTrue(rows)
                if clocked:
                    self.assertEqual(rows[0][0]["rst"], 1)
                for pins, after, *before in rows:
                    for record, types in [(pins, inputs), (after, outputs),
                                          *((old, outputs) for old in before)]:
                        self.assertEqual(record.keys(), types.keys())
                        for key, v in record.items():
                            bits = 1 if types[key] == "bit" else types[key]
                            self.assertTrue(type(v) is int and 0 <= v < 1 << bits)
                seen += len(rows)
            self.assertEqual(seen, count)

    def test_repairs_include_the_faulty_source_and_feedback(self):
        for task in TASKS:
            if task.startswith("generate"):
                self.assertIsNone(starter(task))
            else:
                text = prompt(task, "failure #1")
                self.assertIn(starter(task), text)
                self.assertEqual(text.count("failure #1"), 1)
                self.assertLessEqual(len(starter(task).splitlines()), 32)

    def test_rounding_borrow_and_signed_endpoints(self):
        y = {(p["a"], p["b"], p["c"]): out["y"]
             for p, out in vectors("generate_blend", 65)}
        self.assertEqual((y[0, 1, 0], y[1, 2, 1], y[2, 3, 2]), (0, 2, 2))
        self.assertEqual(y[(2**65-1,) * 3], 2**65-1)
        self.assertEqual(list(vectors("diagnostic_borrow", 1))[1][1], dict(diff=1, borrow=1))
        self.assertEqual(list(vectors("behavior_distance", 1))[1][1], dict(less=0, distance=1))

    def test_simultaneous_consumption_and_replacement(self):
        pairs = list(vectors("generate_pairs", 4))
        self.assertEqual(pairs[4][2]["ready_in"], 0)
        self.assertEqual(pairs[4][0]["data_in"], pairs[5][0]["data_in"])
        _, new, old = pairs[5]
        self.assertEqual((old["ready_in"], old["sum_out"], new["sum_out"]), (1, 23, 18))
        _, new, old = list(vectors("behavior_fork", 4))[3]
        self.assertEqual((old["ready_in"], old["valid_a"], old["data_b"]), (1, 0, 11))
        self.assertEqual((new["data_a"], new["data_b"]), (12, 12))

    def test_shift_exercises_both_endpoints(self):
        for w in WIDTHS:
            for right in (0, 1):
                lost = {out["lost"] for pins, out in vectors("diagnostic_shift", w)
                        if not pins["rst"] and pins["enable"] and pins["right"] == right}
                self.assertEqual(lost, {0, 1})
