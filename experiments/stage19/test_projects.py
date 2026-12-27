from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from ..stage17 import SAMPLES, original
from ..stage17.check import sources
from ..stage17.migrate import replace
from .projects import ROOT, check, wrap


class Projects(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((ROOT / "stage19/projects.json").read_bytes())
        cls.baseline = json.loads((ROOT / "narrow_fix/current17.json").read_bytes())["trial"]

    def test_inputs_and_visibility(self):
        current = json.loads((ROOT / "stage19/current.json").read_bytes())
        self.assertEqual(self.report["compiler"], current["programs"]["default"])
        for top in SAMPLES:
            with self.subTest(top=top), tempfile.TemporaryDirectory() as folder:
                work = Path(folder)
                case = original(work, top)
                replace(top, work, case)
                self.assertEqual(sources(work), self.baseline[top]["sources"])
                row = self.report["projects"][top]
                self.assertEqual(wrap(work, top, case), row["migration"])
                self.assertEqual(sources(work), row["sources"])
                self.assertEqual(work.joinpath("design.xdl").read_text().count("export "),
                                 row["migration"]["public"])

    def test_full_comparison_and_rejections(self):
        data = deepcopy(self.report["projects"])
        check(self.baseline, data)
        fft = data["Fft4"]["hardware"]["sv"]
        fft["cells"] += 48
        with self.assertRaisesRegex(ValueError, "Fft4/sv"):
            check(self.baseline, data)
        fft["cells"] -= 48
        data["Conv"]["pins"] = "different"
        with self.assertRaisesRegex(ValueError, "Conv"):
            check(self.baseline, data)
