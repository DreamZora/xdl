"""Offline evidence, independent bit-routing examples and warning counterexamples."""
from pathlib import Path
from unittest import TestCase

from xumi_tools.extensions import resolve
from extensions.ihp.sg13g2_v13.engine.dual.endpoints import input_use, trace
from extensions.ihp.sg13g2_v13.engine.dual.report import constant_diagnostic
from ..stage57sta.reference import CORNERS, digest
from . import BASE, HERE, NAME, NEW, OLD, load, verify_inventory


class Archive(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load(HERE/"results.json")
        cls.baseline = load(BASE/"results.json")

    def test_versioned_packages(self):
        for name, version, path in [("legacy.lock", "1.2.0", OLD), ("current.lock", "1.3.0", NEW)]:
            lock = load(HERE/name)
            self.assertEqual(lock, resolve([path], base=Path.cwd()).lock())
            self.assertEqual(version, lock["packages"][NAME]["version"])
            self.assertEqual(self.data["locks"][name], digest(HERE/name))
        self.assertEqual(self.data["historical"], {"1": "E_PORT: uncertain",
                         "2": "E_PORT: abandoned", "3": "met"})

    def test_clock_and_phase(self):
        self.assertEqual(self.data["cold"], {"abandoned": [1, 1, 1, 1], "uncertain": [0, 0, 1, 1]})
        for mode in (1, 2, 3):
            proof = self.data["trials"][f"m{mode}-related"]["inventory"]
            verify_inventory(mode, proof)
            for pin, item in proof["ports"].items():
                signal = pin.partition("[")[0]
                self.assertEqual(item["clock"], "tx_clk" if signal in
                                 ("offer", "freeze", "ready", "safe", "serial", "tx_rst") else "rx_clk")
                self.assertEqual(item["bit"], int(pin[-2]) if pin.endswith("]") else 0)

    def test_observations(self):
        timed = waived = 0
        self.assertEqual(len(self.data["trials"]), 6)
        for mode, count in enumerate((98, 110, 116), 1):
            old = self.baseline["modes"][str(mode)]
            for key in ("related", "reviewed"):
                trial = self.data["trials"][f"m{mode}-{key}"]
                self.assertEqual(trial["pairs"], count)
                self.assertEqual(trial["mapped"], old["mapped"])
                self.assertEqual(set(trial["views"]), set(CORNERS))
                constants = verify_inventory(mode, trial["inventory"])
                for corner, view in trial["views"].items():
                    timed += view["observed"]
                    waived += view["waived"]
                    self.assertEqual(view["missing"], 0)
                    self.assertEqual(view["unconstrained"], constants)
                    self.assertEqual(view["points"], old["scenarios"][key]["views"][corner]["points"])
                    self.assertEqual(view["observed"] + view["waived"], 2 * count)
        self.assertEqual((timed, waived), (3852, 36))

    def test_faults(self):
        self.assertEqual(self.data["faults"], {
            "reset_value": "E_STATE", "next": "E_STATE", "abandoned": "E_PORT",
            "uncertain": "E_PORT", "effect": "E_PORT", "offer": "E_PATH",
            "wrong_count": "E_COVERAGE", "same_count": "E_COVERAGE", "repeated": "E_COVERAGE",
            "missing_warning": "E_COVERAGE", "extra_warning": "E_STA", "missing_check": "E_COVERAGE",
            "old_report": "E_STALE", "early_constant": "E_STALE"})


class Proof(TestCase):
    def test_slice_in_concat(self):
        # {literal 2'b10, bus[2:1]} -> only the upper two result bits are provable.
        unit = dict(module="Probe", nodes=[
            dict(id=0, op="const", width=2, value=2, args=[]),
            dict(id=1, op="ref", signal="bus", width=4, args=[]),
            dict(id=2, op="slice", width=2, args=[1], low=1),
            dict(id=3, op="cat", width=4, args=[0, 2])],
            signals=dict(bus=dict(role="input"), q=dict(role="output", drive=3)))
        self.assertEqual(input_use(unit), {"bus": 6})
        for bit in (0, 1):
            self.assertIsNone(trace(unit, 3, bit, {}))
        self.assertEqual([trace(unit, 3, i, {})["value"] for i in (2, 3)], [0, 1])
        unit["nodes"][3]["op"] = "+%"
        self.assertIsNone(trace(unit, 3, 2, {}))

    def test_warning_list(self):
        proof = {"ports": {"fixed": {"status": "constant"}, "unused": {"status": "unused"}}}
        log = "BEGIN token\nLIB model\nWarning: There is 1 unconstrained endpoint.\n  fixed\nClock table\n"
        self.assertEqual(constant_diagnostic(log, proof)[0], ["fixed"])
        for wrong in ("unused", "fixed\n  fixed", "fixed\nWarning: more"):
            with self.assertRaisesRegex(ValueError, "E_COVERAGE"):
                constant_diagnostic(log.replace("fixed", wrong), proof)
