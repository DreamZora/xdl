from dataclasses import replace
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from xumi_tools.verify.formal import Interface, interface, verify
from xumi_tools.verify.trials import Frame, score, simulate, stimulus
from .__main__ import check_formal, configure, controls
from .models import CASES
from .test_formal import COMPILER

ADD = Interface("Adder", dict(a=8, b=8, cin=1), dict(carry=1, sum_out=8))
ELASTIC = Interface("Elastic", dict(clk=1, rst=1, valid_in=1, data_in=8, ready_out=1),
                    dict(ready_in=1, valid_out=1, data_out=8), "clk", "rst")
SPEC = Path(__file__).with_name("Adder.v")


def reference_frames(top, inputs):
    case = CASES[top.name]
    return [Frame(i, x, old, new) for i, (x, (old, new)) in enumerate(
        zip(inputs, case.reference(inputs), strict=True), 1)]


def evaluate(top, frames):
    case = CASES[top.name]
    return score(top, frames, case.reference, case.monitor, case.events)


class TrialTests(unittest.TestCase):
    def test_determinism_and_initial_misses(self):
        short = stimulus(ADD, 2501, 512)
        long = stimulus(ADD, 2501, 4096)
        self.assertEqual(short, long[:512])
        self.assertNotEqual(short, stimulus(ADD, 2502, 512))
        self.assertEqual(evaluate(ADD, reference_frames(ADD, short))["missing"],
                         ["cin_causes_carry"])
        result = evaluate(ADD, reference_frames(ADD, long))
        self.assertEqual(result["status"], "sampled")
        self.assertEqual(result["coverage"]["cin_causes_carry"], dict(hits=3, first=2311))

    def test_distinguish_phases(self):
        inputs = [dict(rst=r, valid_in=1, data_in=d, ready_out=0)
                  for r, d in [(1, 0), (0, 5), (0, 7), (1, 9)]]
        frames = reference_frames(ELASTIC, inputs)
        frames[2] = replace(frames[2], after=frames[2].after | {"data_out": 7})
        frames[3] = replace(frames[3], before=frames[3].before | {"data_out": 7})
        result = evaluate(ELASTIC, frames)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["first"]["difference"]["step"], 3)
        self.assertEqual(result["first"]["equivalence"]["step"], 4)
        self.assertEqual(result["first"]["assertion"]["step"], 4)

    def test_interpreter_protocol(self):
        inputs = stimulus(ELASTIC, 22, 5)
        self.assertEqual(inputs[0]["rst"], 1)
        self.assertNotIn("clk", inputs[0])
        with self.assertRaises(ValueError):
            simulate([], ELASTIC, [inputs[0] | {"rst": 0}])
        with self.assertRaises(ValueError):
            simulate([], ELASTIC, [inputs[0] | {"data_in": None}])
        with patch("xumi_tools.verify.trials.run", return_value="{}\n"), self.assertRaises(RuntimeError):
            simulate([], ELASTIC, inputs)


@unittest.skipUnless(shutil.which(COMPILER) and shutil.which("yosys"), "need Xumi and Yosys")
class ControlTests(unittest.TestCase):
    def test_inactive(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(controls(COMPILER, Path(directory))["status"], "uncovered")

    def test_undefined_reference(self):
        with tempfile.TemporaryDirectory() as directory:
            spec = Path(directory) / "bad.v"
            spec.write_text(SPEC.read_text().replace("xumi_trigger = cin;", "xumi_trigger = 1'bx;"))
            with self.assertRaisesRegex(ValueError, "undefined bit"):
                verify([COMPILER, CASES["Adder"].source], spec)

    def test_invalid_witness(self):
        with tempfile.TemporaryDirectory() as directory:
            case = CASES["Adder"]
            command, _ = configure(Path(directory).resolve(), COMPILER, case, False, True)
            top = interface(command)
            witness = check_formal(command, top, SPEC, "sv", case, True)
            witness["checks"]["equivalence"]["inputs"][0]["cin"] = 0
            with self.assertRaises(RuntimeError):
                check_formal(command, top, SPEC, "sv", case, True, witness)
