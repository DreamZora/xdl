"""Check archived paths against the source and the independent stage 59 oracle."""
import json
import unittest

from .__main__ import BENCH, HERE, MODEL, PARAMS, ROWS, SOURCE, TIMING, digest, events, vectors


class SourceReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE / "results.json").read_bytes())
        cls.cases = cls.report["cases"]

    def test_inputs(self):
        self.assertEqual(self.report["source"], digest(SOURCE))
        self.assertEqual(self.report["bench"], digest(BENCH))
        self.assertEqual(self.report["cold_bench"], digest(HERE / "cold.v"))
        self.assertEqual(self.report["rejected"], ["STAGES=1", "STAGES=4", "MODE=3"])
        self.assertEqual([(c["mode"], c["stages"]) for c in self.cases], [(1, 2), (1, 3), (2, 2), (2, 3)])
        for k, v in dict(model=MODEL, modes=PARAMS, timings=TIMING).items():
            self.assertEqual(self.report["tools"][k], v)

    def test_reset_and_stream(self):
        reference = json.loads((HERE.parent / "stage59dsp/results.json").read_bytes())["cases"]
        for case in self.cases:
            signed, n = case["mode"] == 2, case["stages"]
            device = case["device"]
            key = "SB_MAC16_MUL_" + ("S" if signed else "U") + "_16X16_"
            self.assertEqual(device["mode"], key+"BYPASS")
            other = reference[key + ("ALL_PIPELINE" if n == 3 else "IM_BYPASS")]
            self.assertEqual(case["vectors"], other["simulation"]["vectors"])
            self.assertEqual(case["edges"], ROWS)
            self.assertEqual(case["interpreter"], dict(engine="interpreter", status="ok", events=196703,
                                                       checked=196702))
            self.assertEqual(case["cold"], ["0000"] + ["xxxx"]*n + ["0000"] + ["000a"]*(4-n))
            self.assertEqual(set(case["exports"]), {"sv", "v", "rtlil", "gates"})
            for e in case["exports"].values():
                self.assertEqual(e["cold"], case["cold"])
                self.assertEqual(e["observations"], 196702)
            for k in ("mapped", "routed"):
                self.assertEqual(device[k]["observations"], 196702)
            trial = list(events(list(vectors(signed, n))[:26]))
            # Short high pulse while the clock falls. The visible product must be nonzero.
            self.assertEqual([e[:2] for e in trial[30:35]], [(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)])
            self.assertNotEqual(trial[31][-1], 0)
            self.assertTrue(all(e[-1] == trial[31][-1] for e in trial[32:35]))
            index = 40+3*n
            value = trial[index-1][-1]
            self.assertNotEqual(value, 0)
            self.assertEqual(case["fault"], f"E_MISMATCH: event {index} signal=result expected={value} actual=0")

    def test_mapping_and_paths(self):
        for case in self.cases:
            signed, n = case["mode"] == 2, case["stages"]
            device = case["device"]
            self.assertEqual(device["mapped"]["cells"], dict(SB_MAC16=1, SB_DFF=16*n, SB_DFFSR=32))
            self.assertEqual(device["routed"]["cells"],
                             dict(SB_MAC16=1, SB_GB=2, SB_IO=34, ICESTORM_LC=34+16*n-signed))
            check = device["timing"]
            self.assertEqual(check["fabric_paths"], 16*n)
            self.assertEqual(check["product_paths"], 280 if signed else 204)
            self.assertEqual(check["arrivals"], 16*(n+1))
            self.assertEqual(check["ceil_ps"], check["worst"]["ceil_ps"])
            self.assertIn(check["ceil_ps"]-check["period_ps"], (0, 1))
            self.assertEqual(check["slack_ps"], 20000-check["ceil_ps"])
            self.assertGreater(check["slack_ps"], 0)
            self.assertEqual(check["data_setup"], "met")
