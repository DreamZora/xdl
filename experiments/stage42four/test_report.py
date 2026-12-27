"""Reconstruct the archived per-boundary observations from independent vectors and deltas."""

from hashlib import sha256
import json
import unittest

from . import BUILDS, CASES, HERE, differences, source, vectors
from .__main__ import fingerprint
from .snapshot import boundaries


class Report(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_text())
        cls.old = json.loads((HERE.parent/"stage39four/results.json").read_text())["cases"]

    def restore(self, raw, pattern):
        samples = raw.copy()
        for k, delta in pattern.items():
            value = raw[k]
            for cycle, phase, want, got in delta:
                pos = 8*(cycle-1) + (4 if phase == "after" else 0)
                self.assertEqual(value[pos:pos+4], want)
                value = value[:pos]+got+value[pos+4:]
            self.assertEqual(differences(raw[k], value), delta)
            samples[k] = value
        return samples

    def test_all_checkpoints_and_mutations(self):
        cases = self.report["cases"]
        self.assertEqual(len(cases), 8)
        self.assertNotEqual(*self.report["compilers"].values())
        self.assertTrue(self.report["versions"]["yosys"].startswith("Yosys 0.52 "))
        for mode, writes, depth in CASES:
            name = f"{mode}-{writes}-4x{depth}"
            case = cases[name]
            pins, raw, ff = vectors(mode, writes, depth)
            self.assertEqual(case["source"], sha256(source(mode, writes).encode()).hexdigest())
            self.assertEqual(case["vectors"], fingerprint(pins))
            self.assertEqual(case["oracle"], fingerprint(raw))
            self.assertEqual(case["cycles"], sum(len(v.splitlines()) for v in pins.values()))
            for build, source_file in BUILDS.items():
                with self.subTest(case=name, build=build):
                    run = case[build]
                    self.assertEqual(run["input"], self.old[name]["sha256"][source_file])
                    self.assertEqual(run["faults"], dict(hold=[depth+3, "after", "1111", "0101"],
                                                         startup=[1, "before", "xxxx", "0000"]))
                    self.assertEqual(run["undriven"], 4*((depth == 3)+(build == "word")))
                    history, last = [], raw
                    for t in run["transitions"]:
                        self.assertGreater(t["index"], len(history))
                        history.extend([last]*(t["index"]-len(history)))
                        observed = self.restore(raw, self.report["patterns"][t["state"]])
                        self.assertNotEqual(observed, last)
                        if len(history) == run["transitions"][0]["index"] and build == "default":
                            self.assertEqual(observed, ff)
                        for probe in ("startup", "reset", "hold", "rst-x", "rst-z"):
                            self.assertEqual(observed[probe], raw[probe])
                        last = observed
                    self.assertLess(len(history), run["boundaries"])
                    history.extend([last]*(run["boundaries"]-len(history)))
                    self.assertEqual(fingerprint(history), run["observations"])

    def test_which_steps_change_the_trace(self):
        for mode, writes, depth in CASES:
            case = self.report["cases"][f"{mode}-{writes}-4x{depth}"]
            for build in BUILDS:
                run = case[build]
                changed = dict(direct="exit", keepdc="exit", nodffe="entry")
                controls = {"2.19.15": changed, "2.22": dict(noabc="entry")}
                steps = ["MEMORY_MAP", "OPT_DFF", "ABC"]
                if build == "default":
                    steps.insert(0, "OPT_DFF")
                    if depth == 3:
                        steps.insert(-1, "TECHMAP")
                    controls["2.8.6"] = changed
                elif depth == 3:
                    controls["2.8.6"] = dict.fromkeys(changed, "same")
                self.assertEqual(run["controls"], controls)
                self.assertEqual([t["step"] for t in run["transitions"]], steps)
                for t in run["transitions"]:
                    delta = self.report["patterns"][t["state"]]
                    if t["step"] == "MEMORY_MAP":
                        self.assertEqual(delta["we-x"][0], [depth+6, "after", "1111", "1x1x"])
                        self.assertEqual(delta["wa-x"][0], [depth+6, "after", "1111", "xxxx"])
                        self.assertEqual(delta["rst_write-x"][0], delta["wa-x"][0])
                    if t["entry"] == "2.19.15":
                        for k in ("we-x", "wa-x", "rst_write-x"):
                            self.assertNotIn(k, delta)
                self.assertEqual(delta["we-x"][0], [depth+3, "after", "xxxx", "1x1x"])
                self.assertEqual(delta["data-z"][0], [depth+3, "after", "x0x1", "z0z1"])
                self.assertEqual("mask-x" in delta, writes == "mask")
                self.assertEqual("re-x" in delta, build == "default")

    def test_incomplete_boundary_log_is_rejected(self):
        log = """2. Executing SYNTH pass.
2.8.6. Executing OPT_DFF pass.
2.15.5. Executing MEMORY_DFF pass.
2.18. Executing MEMORY_MAP pass.
2.20. Executing TECHMAP pass.
2.20.1. Executing Verilog-2005 frontend.
2.22. Executing ABC pass.
2.22.1. Extracting gate netlist.
3. Executing Verilog backend.
"""
        self.assertEqual(len(boundaries(log)), 7)
        with self.assertRaisesRegex(ValueError, "unexpected"):
            boundaries("")
        with self.assertRaisesRegex(ValueError, "missing MEMORY_MAP"):
            boundaries(log.replace("MEMORY_MAP", "OTHER"))
        with self.assertRaisesRegex(ValueError, "repeated"):
            boundaries(log.replace("2.18.", "2.8.6."))
