"""Verify mapped trace coverage and the response to corrupted input pins."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

from xumi_tools.project import digest
from ..stage30c.measure import load
from ..stage35a import DRIVE, script
from ..stage40b import HERE
from . import miswire, replay, verify


class MappedReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = load(Path(__file__).with_name("report.json"))["cases"]

    def test_rebuild_normal_and_faulty_trace_digests(self):
        old = load(HERE/"results.json")["cases"]
        self.assertEqual(set(self.cases), {"rtlil", "gates"})
        for fmt, lag in (("rtlil", 2), ("gates", 3)):
            case = self.cases[fmt]
            result = case["replay"]
            verify(result, lag)
            prior = old[f"{lag}-normal"]
            for name in ("Dispatch.xum", "Probe.xum"):
                self.assertEqual(case["files"][name], prior["files"][name])
            self.assertEqual(result["files"]["bench.sv"], digest(HERE/"bench.sv"))
            self.assertEqual(case["files"]["design.il"], prior["hardware"][fmt]["source"])
            self.assertEqual(case["files"]["map.ys"],
                             sha256(script("size").replace("Probe", "Dispatch").encode()).hexdigest())
            self.assertEqual(case["files"]["abc.constr"], sha256(DRIVE.encode()).hexdigest())
            self.assertEqual(result["faults"]["msb"]["first"]["event"], 2*(68+lag))
            self.assertEqual(result["faults"]["ready"]["first"]["event"], 4452)
            self.assertEqual(result["faults"]["ready"]["events"], 4452 if lag == 2 else 4454)
            for path in prior["hardware"].values():
                self.assertEqual(result["trace"], path["after"])
                self.assertEqual(result["trace"], path["before"])

    def test_missing_checks_and_wrong_phase(self):
        for field, value in (("events", 4452), ("changed_pins", 0), ("trace", "0"*64),
                             ("phase", "before")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                result = deepcopy(self.cases["gates"]["replay"])
                ready = result["faults"]["ready"]
                (ready["first"] if field == "phase" else ready)[field] = value
                verify(result, 3)

    def test_no_partial_rewire(self):
        ready = ("module Dispatch(ready_out);\n  input ready_out;\n  wire ready_out;\n"
                 "    .A1(ready_out),\n    .D(ready_out)\n")
        bad, count = miswire(ready, "ready")
        self.assertEqual(count, 2)
        self.assertEqual(bad.count("(1'b1)"), 2)
        with self.assertRaises(ValueError):
            miswire(ready+"assign hidden = ready_out;\n", "ready")
        with self.assertRaises(ValueError):
            miswire(ready, "msb")

    def test_wrong_library_rejected_before_simulation(self):
        with tempfile.TemporaryDirectory() as root:
            work = Path(root)
            (work/"map.lib").write_bytes(b"not the selected model")
            with self.assertRaisesRegex(ValueError, "wrong SG13G2"):
                replay(work, 2)
            self.assertFalse((work/"replay41").exists())
