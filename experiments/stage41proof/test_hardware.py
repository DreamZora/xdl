"""Offline consistency of 41b hardware results and the independent 40b event oracle."""
from copy import deepcopy
from hashlib import sha256
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.project import digest
from ..stage30c.measure import load
from ..stage40b import HERE as PRIOR, reference, schedule
from ..stage40b.run import FAULTS, READ, SYNTH, fault_target, inputs
from .hardware import HERE, caller, compare


class DispatchHardware(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = load(HERE/"hardware.json")
        cls.prior = load(PRIOR/"results.json")["cases"]
        cls.cases = cls.report["cases"]
        cls.rows = schedule()

    def test_unchanged_pins_and_first_fault(self):
        self.assertEqual(self.report["synth"], SYNTH)
        self.assertEqual(self.cases.keys(), self.prior.keys())
        for lag in (2, 3):
            expected, stats = reference(self.rows, lag)
            self.assertEqual(len(expected), 8792)
            for fault in (None, *FAULTS):
                name = f"{lag}-{fault or 'normal'}"
                case = self.cases[name]
                compare(case, self.prior[name])
                target = fault_target(self.rows, lag, fault)
                self.assertEqual(case["first"], target)
                self.assertEqual(case["cycles"], target["cycle"] if target else 4396)
                self.assertEqual(case["stats"], None if target else stats)
                self.assertEqual(case["files"]["Dispatch.xum"], sha256(caller(fault).encode()).hexdigest())
                with TemporaryDirectory() as tmp:
                    work = Path(tmp)/"case"
                    inputs(work, self.rows[:case["cycles"]], lag, None)
                    for file in ("Probe.xum", "bench.sv", "events.jsonl", "stim.txt"):
                        self.assertEqual(case["files"][file], digest(work/file))

    def test_state_delta_and_structure(self):
        for name, case in self.cases.items():
            self.assertEqual(case["hardware"].keys(), READ.keys())
            lag = case["lag"]
            for fmt, hw in case["hardware"].items():
                with self.subTest(name=name, fmt=fmt):
                    self.assertEqual(hw["raw_bits"], {"Dispatch": 410, "Probe$W$65": 205 if lag == 2 else 271})
                    self.assertEqual(hw["counts"]["latches"], 0)
                    self.assertNotEqual(hw["source"], self.prior[name]["hardware"][fmt]["source"])
                    if not case["first"]:
                        self.assertEqual(hw["counts"]["flops"], 598 if lag == 2 else 681)
                        self.assertEqual(hw["counts"]["state_minus_estimate"], -17 if lag == 2 else 0)

    def test_reject_wrong_trace_even_with_matching_aggregate_counts(self):
        for fmt, phase in product(READ, ("before", "after")):
            corrupt = deepcopy(self.cases["2-normal"])
            corrupt["hardware"][fmt][phase] = self.cases["3-normal"]["hardware"][fmt][phase]
            with self.subTest(fmt=fmt, phase=phase), self.assertRaisesRegex(ValueError, "changed observed"):
                compare(corrupt, self.prior["2-normal"])
