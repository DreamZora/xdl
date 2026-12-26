from collections import Counter
from dataclasses import replace
import json
from pathlib import Path
import unittest

from ..reference import fixtures
from . import beats
from .audit import audit, summary


class TiledProduct(unittest.TestCase):
    def test_every_partial_and_destination(self):
        archived = json.loads(Path(__file__).with_name("results.json").read_text())
        for case in fixtures():
            trace = audit(case, beats(case))
            self.assertEqual(summary(trace), archived[case.name])
            starts = trace["starts"]
            self.assertEqual([s["slot"] for s in starts], [0, 1] * 63)
            self.assertEqual([s["banks"] for s in starts], ([4] * 6 + [3]) * 18)
            self.assertEqual(Counter(b["bank"] for b in trace["loads"]),
                             {0: 126, 1: 126, 2: 126, 3: 108})
            useful = 0
            for s in starts:
                first = 4 * s["kb"]
                if s["banks"] == 3:
                    self.assertEqual([row[-1] for row in s["a"]], [0] * 4)
                    self.assertEqual(s["b"][-1], [0] * 4)
                for pe in range(16):
                    r, c = divmod(pe, 4)
                    m = 4 * s["mb"] + r
                    n = 4 * s["nb"] + c
                    products = []
                    if m < 35 and n < 5:
                        y, x = divmod(m, 7)
                        for k in range(first + s["banks"]):
                            dy, dx, ch = k // 9, k // 3 % 3, k % 3
                            a = case.pixels[(y + dy) * 27 + 3 * (x + dx) + ch]
                            products.append(a * case.weights[27 * n + k])
                        useful += s["banks"]
                    self.assertEqual(s["partial"][pe], sum(products[first:]))
                    self.assertEqual(s["cumulative"][pe], sum(products))
            self.assertEqual(useful, 4725)
            self.assertEqual(sorted(w["dest"] for w in trace["writes"]), list(range(175)))
            for w in trace["writes"]:
                self.assertEqual(w["value"], case.sums[w["dest"]])
                self.assertEqual(w["q"], case.quantized[w["dest"]])

    def test_order_poison_and_tail_fetch(self):
        case = fixtures()[0]
        good = beats(case)
        for index, changes, message in [
                (27, dict(k=1), "out of order"),
                (27, dict(b=good[27].b ^ 256), r"B\[1\] at None"),
                (54, dict(a_addr=(12, 15, 18, 21)), "A addresses"),
                (485, dict(a_addr=(182, 185, 188, 0)), "A addresses"),
                (485, dict(b_addr=(134, 135, None, None)), "B addresses")]:
            bad = good.copy()
            bad[index] = replace(bad[index], **changes)
            with self.assertRaisesRegex(ValueError, f"transfer {index} .*{message}"):
                audit(case, bad)
        with self.assertRaisesRegex(ValueError, "expected 486"):
            audit(case, good[:-1])
        bad_result = replace(case, sums=(*case.sums[:-1], case.sums[-1] + 1))
        with self.assertRaisesRegex(ValueError, r"transfer 485 .*PE\[2,0\].*174"):
            audit(bad_result, good)
