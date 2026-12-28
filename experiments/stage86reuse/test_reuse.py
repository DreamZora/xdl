"""Check per-edit evidence, including failure modes of the measurement."""
from collections import Counter
from itertools import permutations
import json
import unittest

from ..stage86edits import STEPS
from . import CPUS, HERE, LABELS, schedule
from .count import verify
from .report import contrast, reduce_step, FIELDS


class Reuse(unittest.TestCase):
    def test_balance(self):
        for cpu in CPUS:
            for step in STEPS:
                orders = Counter(order for i, s, order in schedule(cpu) if i and s == step)
                self.assertEqual(orders, dict.fromkeys(permutations(LABELS), 17))

    def test_guards(self):
        for values, decision in (((100, 100, 90), "faster"), ((100, 100, 98), "unproven"),
                                 ((100, 100, 109), "slower"), ((100, 120, 90), "uncertain"),
                                 ((0, 100, 99), "no_resolution")):
            group = {k: [dict(m=v)] for k, v in zip(LABELS, values, strict=True)}
            self.assertEqual(contrast(group, "m")["status"], decision)
        rows = [dict(label=k, **dict.fromkeys(FIELDS, 100 if k != "B" else 111 if i < 6 else 80))
                for i in range(102) for k in LABELS]
        step = reduce_step(rows)
        self.assertEqual(step["wall"]["status"], "faster")
        self.assertTrue(step["tail_risk"])

    def test_actual_summary_constructions(self):
        data = json.loads((HERE/"counts.json").read_bytes())
        verify(data)
        rows = data["systems"]["r6c"]["B"]
        rows["image"]["markers"].remove("+BootRom")
        with self.assertRaisesRegex(ValueError, "wrong reuse"):
            verify(data)

    def test_missing_parent_check(self):
        data = json.loads((HERE/"counts.json").read_bytes())
        data["systems"]["n4b"]["B"]["port"]["markers"].clear()
        with self.assertRaisesRegex(ValueError, "wrong reuse"):
            verify(data)

    def test_dense_graph_memory_and_diagnostic(self):
        import gzip
        from .fanout import verify as check

        data = json.loads(gzip.decompress((HERE/"fanout.json.gz").read_bytes()))
        self.assertEqual([n for n, row in check(data).items() if row["risk"]], [64, 128, 256, 512])
        data["cases"]["512"]["replies"]["loop"] = data["cases"]["256"]["replies"]["loop"]
        with self.assertRaisesRegex(ValueError, "incomplete cycle"):
            check(data)
