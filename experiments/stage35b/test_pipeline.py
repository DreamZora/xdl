"""Offline checks. Run experiments.stage35b to rebuild mapped hardware and timing."""

from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
from itertools import product
import unittest

from experiments.stage30c import WIDTHS, FORMATS, vectors
from xumi_tools.project import digest
from xumi_tools.timing import LIBRARIES
from . import CONFIGS, HERE, latency, source
from .measure import REFERENCE, load
from .replay import test_data as stimulus
from .support import pairs


class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load(HERE/"report.json")
        cls.rows = cls.data["rows"]
        cls.old = load(REFERENCE/"report.json")

    def test_matrix_and_constraints(self):
        keys = [(r["width"], r["fmt"], (r["radix"], r["fused"])) for r in self.rows]
        self.assertEqual(keys, list(product(WIDTHS, FORMATS, CONFIGS)))
        self.assertEqual(self.data["libraries"], LIBRARIES)
        self.assertEqual(self.data["baseline"], digest(REFERENCE/"report.json"))
        self.assertEqual(self.data["tools"], self.old["tools"])
        refs = {(r["width"], r["fmt"]): r for r in self.old["rows"] if r["name"] == "tree"}
        for r in self.rows:
            prior = refs[r["width"], r["fmt"]]
            for name in ("probe.xumt", "design.sdc", "generic.ys", "map.ys", "vectors.txt"):
                self.assertEqual(r["sha256"][name], prior["sha256"][name])

    def test_inputs_and_delayed_fault(self):
        for r in self.rows:
            key = r["width"], r["radix"], r["fused"]
            for name, wrong in (("Probe.xum", False), ("Early.xum", True)):
                self.assertEqual(r["sha256"][name], sha256(source(*key, early=wrong).encode()).hexdigest())
            for name in ("bench.sv", "check.v"):
                self.assertEqual(r["sha256"][name], digest(HERE/name))
            self.assertEqual(r["sha256"]["reference.v"], digest(HERE.parent/"stage30b/reference.v"))
            self.assertEqual(r["sha256"]["vectors.txt"], sha256(stimulus(key[0]).encode()).hexdigest())
            self.assertEqual(r["vectors"], len(list(vectors(key[0]))))
            self.assertEqual(r["latency"], latency(*key))
            self.assertEqual(r["proof_frame"], latency(*key)+2)
            initial = dict(selected=0, valid=0, multiple=0)
            self.assertEqual(r["first_fault"], dict(event=2*(latency(*key)+1), vector=1,
                                                    expected=initial, actual=dict(initial, multiple=1)))

    def test_support_and_path_length(self):
        # A bit at i can reach both flags but no selection below i.
        for w, (radix, fused) in product(WIDTHS, CONFIGS):
            edges = list(pairs(w, radix, fused))
            self.assertEqual(len(edges), len(set(edges)))
            fanout = defaultdict(set)
            for a, b in edges:
                fanout[a].add(b)
            for bit in range(w):
                wave = {f"entry[{bit}]"}
                for _ in range(latency(w, radix, fused)):
                    wave = set().union(*(fanout[node] for node in wave))
                self.assertEqual(wave, {"any_r[0]", "many_r[0]"} |
                                 {f"picked[{i}]" for i in range(bit, w)})

    def test_all_timing_checks(self):
        for r in self.rows:
            edges = set(pairs(r["width"], r["radix"], r["fused"]))
            regs = {a for a, b in edges} & {b for a, b in edges}
            self.assertEqual(r["pairs"], len(edges))
            for kind in ("generic", "mapped"):
                self.assertEqual(r[kind]["flops"], len(regs))
            self.assertEqual(r["cut"]["missing"], 2)
            self.assertTrue(r["cut"]["diagnostic"].startswith("E_COVERAGE:"))
            self.assertEqual(r["views"].keys(), LIBRARIES.keys())
            for corner, view in r["views"].items():
                self.assertEqual(view["observed"], 2*len(edges))
                for mode in ("min", "max"):
                    point = view[mode]
                    self.assertIn((point["start"], point["end"]), edges)
                    delta = point["arrival_fs"] - point["required_fs"]
                    slack_fs = Decimal(point["slack_ns"])*10**6
                    self.assertLessEqual(abs(slack_fs-(delta if mode == "min" else -delta)), 2)
                    self.assertEqual(slack_fs < 0, point["violations"] > 0)

    def test_decisions_and_rejections(self):
        bad = {(r["width"], r["fmt"], r["radix"], corner, mode): view[mode]["violations"]
               for r in self.rows for corner, view in r["views"].items() for mode in ("min", "max")
               if view[mode]["violations"]}
        slow = "slow_1p08V_125C"
        self.assertEqual(bad, {(65, "gates", "8x9", slow, "max"): 3,
                               (65, "rtlil", "9", slow, "max"): 36,
                               (65, "gates", "9", slow, "max"): 30})
        for width, delay in [(32, 2), (65, 3)]:
            candidates = [r for r in self.rows if r["width"] == width and r["fused"]
                          and not any(b[0] == width and b[2] == r["radix"] for b in bad)]
            for fmt in FORMATS:
                scores = {r["radix"]: (r["latency"], Decimal(r["mapped"]["area"]))
                          for r in candidates if r["fmt"] == fmt}
                self.assertEqual(scores["8"], min(scores.values()))
                self.assertEqual(scores["8"][0], delay)
