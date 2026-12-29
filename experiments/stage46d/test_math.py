"""Offline checks for the arithmetic pin models and paired hardware evidence."""
from hashlib import sha256
import json
from pathlib import Path
from unittest import TestCase

from experiments.legacy_release import ROOT as V1
from ..stage6a.oracle import vectors_text
from ..stage7d.measure import digest
from ..stage22.hardware import FORMATS
from . import arithmetic, arithmetic_case, shifts
from .__main__ import jobs
from .runner import FAULTS, LIB, MATH


class Arithmetic(TestCase):
    def test_carry_borrow_and_overflow_are_distinct(self):
        for w in (1, 3, 4):
            seen = set()
            case = arithmetic_case(w)
            self.assertEqual(len(case.vectors), 2**(2*w+1))
            for pins, out in case.vectors:
                a, b, e = pins.values()
                seen.add((a, b, e))
                self.assertEqual(out["sum"] + (out["carry"] << w), a+b+e)
                self.assertEqual(out["difference"] - (out["borrow"] << w), a-b-e)
                self.assertEqual({out["minimum"], out["maximum"]}, {a, b})
                self.assertEqual(out["magnitude"], min(a, 2**w-a))
            self.assertEqual(len(seen), len(case.vectors))
        pos = arithmetic(8, 127, 0, 1)
        neg = arithmetic(8, 128, 0, 1)
        self.assertEqual((pos["carry"], pos["add_overflow"], pos["sum_s"]), (0, 1, 127))
        self.assertEqual((neg["borrow"], neg["sub_overflow"], neg["difference_s"]), (0, 1, 128))
        self.assertEqual(neg["magnitude"], 128)
        self.assertEqual(arithmetic(8, 255, 1, 0)["sum_u"], 255)
        self.assertEqual(arithmetic(8, 0, 255, 1)["difference_u"], 0)

    def test_shift_boundaries(self):
        for w in (1, 3, 8, 17, 64):
            sign = 1 << (w-1)
            for amount in range(1 << w.bit_length()):
                for arith in (0, 1):
                    out = shifts(w, w, sign, amount, arith)
                    fill = ((1 << w)-1) if arith else 0
                    self.assertEqual(out["fixed_left"], 0)
                    self.assertEqual(out["fixed_right"], fill)
                    if amount >= w:
                        self.assertEqual((out["left"], out["right"]), (0, fill))
                    if not amount:
                        self.assertEqual((out["left"], out["right"]), (sign, sign))


class Records(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(Path(__file__).with_name("results.json").read_bytes())
        cls.rows = cls.data["cases"]

    def test_inputs_engines_and_hardware(self):
        expected = set()
        total = 0
        for case, variant in jobs():
            key = case.key+"/"+variant
            expected.add(key)
            row = self.rows[key]
            self.assertEqual(row["samples"], len(case.vectors))
            self.assertEqual(row["vectors"], sha256(vectors_text(case).encode()).hexdigest())
            self.assertEqual(set(row["outputs"]), set(FORMATS))
            self.assertEqual(set(row["cost"]), set(FORMATS))
            outcome = "detected" if variant in FAULTS else "passed"
            self.assertEqual(row["engines"], dict(interpreter=outcome, orc=outcome))
            if variant in FAULTS:
                self.assertEqual(row["first"], list(FAULTS[variant][-1]))
                n, phase, pin, want, got = row["first"]
                self.assertEqual((phase, want), ("after", case.vectors[n-1][1][pin]))
                self.assertNotEqual(want, got)
            else:
                self.assertIsNone(row["first"])
                total += row["samples"]
                for cost in row["cost"].values():
                    self.assertEqual(cost["flops"], case.state_bits)
        self.assertEqual(set(self.rows), expected)
        self.assertEqual((len(expected), len(FAULTS), total), (27, 9, 29780))

    def test_sources_and_rejections(self):
        self.assertEqual(self.data["library"],
                         {k: digest(V1/LIB/(k+".xdl")) for k in ("math", *MATH)})
        errors = {"orc": "129 bits", "unbound": "E_IMPORT", "zero": "E_PARAM",
                  "N=0": "E_PARAM", "N=9": "N <= W failed", "W=65": "W <= 64 failed"}
        for key, detail in errors.items():
            self.assertIn(detail, self.data["errors"][key])

    def test_costs_include_regressions(self):
        old = self.rows["Fft4/explicit"]["cost"]
        narrow = self.rows["Fft4/library"]["cost"]
        self.assertEqual(old, self.rows["Fft4/wide"]["cost"])
        self.assertLess(narrow["sv"]["combinational"], old["sv"]["combinational"])
        self.assertGreater(narrow["gates"]["combinational"], old["gates"]["combinational"])
        self.assertGreater(narrow["sv"]["depth"], old["sv"]["depth"])
        for name in ("Alu32", "Saturate_W8"):
            for target in FORMATS:
                self.assertLess(self.rows[name+"/library"]["cost"][target]["combinational"],
                                self.rows[name+"/explicit"]["cost"][target]["combinational"])
