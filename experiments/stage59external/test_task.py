"""Keep failure diagnostics and the explicit target invocation separate."""
from pathlib import Path
import signal
from subprocess import CompletedProcess
import unittest

from xumi_tools.mapping.__main__ import check_synthesis
from xumi_tools.extensions import resolve
from ..stage59source.__main__ import SOURCE


class Task(unittest.TestCase):
    def test_completed_process(self):
        for code, stderr, message in [
            (-signal.SIGSEGV, b"", "SIGSEGV"),
            (3, b"profile rejected\n", "exit 3.*profile rejected"),
            (-999, b"", "signal 999"),
        ]:
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, message):
                check_synthesis(CompletedProcess(["yosys"], code, stderr=stderr))
        check_synthesis(CompletedProcess(["yosys"], 0, stderr=b""))

    def test_task(self):
        root = Path(__file__).resolve().parents[2]
        pkg = root / "extensions/ice40/product"
        record = resolve([pkg], base=root).lock()["packages"]["ice40.product"]
        self.assertEqual(record["version"], "1.1.0")
        self.assertIn("map_external.py", record["files"])
        self.assertIn("map_product.py", record["files"])

    def test_external_deliveries(self):
        import json
        from hashlib import sha256

        here = Path(__file__).resolve().parent
        root = here.parents[1]
        data = json.loads((here / "results.json").read_bytes())
        self.assertEqual(data["package"],
                         resolve([root / "extensions/ice40/product"], base=root).lock()
                         ["packages"]["ice40.product"]["files"])
        original = json.loads((here.parent / "stage59source/results.json").read_bytes())
        self.assertEqual(len(data["cases"]), 8)
        for form, source in (("explicit", SOURCE),
                             ("packed", here.parent / "stage59packed/Product.xum")):
            for case in original["cases"]:
                mode, stages = case["mode"], case["stages"]
                row = data["cases"][f"{form}-{mode}-{stages}"]
                self.assertEqual(row["source"], sha256(source.read_bytes()).hexdigest())
                self.assertIn("techmap -map +/mul2dsp.v -map +/ice40/dsp_map.v", row["script"])
                self.assertNotIn("-dsp", row["script"])
                device = row["device"]
                if form == "explicit":
                    self.assertEqual(device, case["device"])
                self.assertEqual(device["mode"], case["device"]["mode"])
                self.assertEqual(device["mapped"]["cells"],
                                 dict(SB_MAC16=1, SB_DFFSR=32, SB_DFF=16*stages))
                for phase in ("mapped", "routed"):
                    self.assertEqual(device[phase]["observations"], 196702)
                check = device["timing"]
                self.assertEqual(check["arrivals"], 16*(stages+1))
                self.assertEqual(check["product_paths"], 204 if mode == 1 else 280)
                self.assertEqual(check["fabric_paths"], 16*stages)
                self.assertEqual(check["data_setup"], "met")
                self.assertGreater(check["slack_ps"], 0)
                self.assertEqual(check["slack_ps"] + check["ceil_ps"], 20000)
